"""Testes de ponta a ponta. Precisam da aplicação no ar (make up)."""
import asyncio
import base64
import io
import os
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import httpx2
import pytest
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientMetadata
from PIL import Image

BASE = os.environ.get("ORCAI_URL", "http://localhost:8801")
KEY = os.environ.get("INTERNAL_KEY", "local-internal-key")


class Web:
    """Uma pessoa logada, como o front faz."""

    def __init__(self):
        self.ip = str(uuid.uuid4())
        self.email = f"{uuid.uuid4().hex[:12]}@exemplo.test"
        self.password = "senha-" + uuid.uuid4().hex
        self.http = httpx.Client(base_url=BASE, headers={"X-Internal-Key": KEY, "X-Client-IP": self.ip}, timeout=60)
        r = self.post("/api/register", email=self.email, password=self.password)
        self.http.headers["Authorization"] = "Bearer " + r.json()["token"]

    def post(self, path, **body):
        return self.http.post(path, json=body)

    def get(self, path, **kw):
        return self.http.get(path, **kw)

    def new_file(self, name="Teste"):
        r = self.post("/api/files", name=name)
        assert r.status_code == 200, r.text
        return r.json()


class Memory:
    tokens = None
    info = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, t):
        self.tokens = t

    async def get_client_info(self):
        return self.info

    async def set_client_info(self, i):
        self.info = i


def approve(web: Web, url: str) -> dict:
    r = httpx.get(url)
    assert r.status_code == 302, r.text
    pedido = parse_qs(urlsplit(r.headers["location"]).query)["pedido"][0]
    assert web.get(f"/api/oauth/request/{pedido}").json()["name"] == "Cliente de teste"
    back = web.post("/api/oauth/decision", id=pedido, allow=True).json()["url"]
    return {k: v[0] for k, v in parse_qs(urlsplit(back).query).items()}


async def connect_and(web: Web, fn, store=None):
    result = {}

    async def redirect(url):
        result.update(approve(web, url))

    async def callback():
        return AuthorizationCodeResult(code=result["code"], state=result.get("state"), iss=result.get("iss"))

    meta = OAuthClientMetadata(client_name="Cliente de teste", redirect_uris=["http://localhost:9999/cb"],
                               grant_types=["authorization_code", "refresh_token"], response_types=["code"])
    auth = OAuthClientProvider(BASE + "/mcp", meta, store or Memory(), redirect, callback)
    async with httpx2.AsyncClient(auth=auth, timeout=60) as http:
        async with Client(streamable_http_client(BASE + "/mcp", http_client=http)) as client:
            return await fn(client)


def run(web, fn, store=None):
    return asyncio.run(connect_and(web, fn, store))


async def call(client, name, /, **args):
    r = await client.call_tool(name, args)
    assert not r.is_error, r.content
    return r.structured_content


async def error(client, name, /, **args):
    r = await client.call_tool(name, args)
    assert r.is_error
    return r.content[0].text


def png(size=(300, 120)):
    out = io.BytesIO()
    Image.new("RGB", size, "#d4a017").save(out, "PNG")
    return out.getvalue()


def test_mcp_flow():
    web = Web()

    async def flow(c):
        names = {t.name for t in (await c.list_tools()).tools}
        assert names == {"list_files", "create_file", "read_file", "edit_file", "update_data", "render_preview",
                         "list_assets", "save_version", "list_versions", "restore_version", "export_pdf",
                         "add_image", "create_upload_link", "view_image"}
        f = await call(c, "create_file", name="Escada")
        fid, rev = f["file_id"], f["revision"]
        full = await call(c, "read_file", file_id=fid)
        assert "data" in full and "#let d = json" in full["source"]

        u = await call(c, "update_data", file_id=fid, revision=rev, changes={
            "cliente": {"nome": "Padaria Ünïcode #1"}, "desconto_geral": {"tipo": "valor", "valor": "100.50"},
            "itens": [{"descricao": "Mesa *inox* $x$", "quantidade": "2", "preco_unitario": "1709.40"}]})
        assert u["revision"] == rev + 1 and u["data"]["itens"][0]["unidade"] == "un"
        # revisão antiga
        assert "antiga" in await error(c, "update_data", file_id=fid, revision=rev, changes={"prazo": "x"})
        assert "antiga" in await error(c, "edit_file", file_id=fid, revision=rev, edits=[{"old_text": "a", "new_text": "b"}])
        # dados inválidos
        assert "Dados inválidos" in await error(c, "update_data", file_id=fid, revision=rev + 1, changes={"total": 1})
        # erro de compilação: linha no retorno e nada salvo
        msg = await error(c, "edit_file", file_id=fid, revision=rev + 1,
                          edits=[{"old_text": '#let tinta = rgb("#222222")', "new_text": "#let tinta = naoexiste"}])
        assert "main.typ, linha" in msg and "naoexiste" in msg
        assert (await call(c, "read_file", file_id=fid))["revision"] == rev + 1
        # design
        e = await call(c, "edit_file", file_id=fid, revision=rev + 1,
                       edits=[{"old_text": 'dourado = rgb("#d4a017")', "new_text": 'dourado = rgb("#0a7d5a")'}])
        assert e["revision"] == rev + 2
        # versões
        await call(c, "save_version", file_id=fid, name="Verde")
        vs = (await call(c, "list_versions", file_id=fid))["versions"]
        first = min(vs, key=lambda v: v["revision"])
        r = await call(c, "restore_version", file_id=fid, version_id=first["version_id"])
        assert r["revision"] == rev + 3
        assert "d4a017" in (await call(c, "read_file", file_id=fid))["source"]
        # prévia e PDF
        p = await c.call_tool("render_preview", {"file_id": fid})
        assert sum(x.type == "image" for x in p.content) == r["pages"]
        url = (await call(c, "export_pdf", file_id=fid))["url"]
        assert httpx.get(url).content.startswith(b"%PDF")
        assert httpx.get(url[:-2] + "xx").status_code == 404
        return fid

    store = Memory()
    fid = run(web, flow, store)
    assert web.get(f"/api/files/{fid}/pdf").content.startswith(b"%PDF")
    # revogação
    grant = web.get("/api/grants").json()[0]
    assert grant["name"] == "Cliente de teste"
    head = {"Authorization": f"Bearer {store.tokens.access_token}"}
    web.post("/api/grants/revoke", id=grant["id"])
    assert httpx.post(BASE + "/mcp", headers=head, json={}).status_code == 401


def test_isolation_between_users():
    a, b = Web(), Web()
    f = a.new_file()
    for path in ("", "/state", "/pdf", "/source", "/pages/1"):
        assert b.get(f"/api/files/{f['id']}{path}").status_code == 404
    for path in ("/trash", "/duplicate"):
        assert b.post(f"/api/files/{f['id']}{path}").status_code == 404
    assert b.post(f"/api/files/{f['id']}/rename", name="x").status_code == 404

    async def attack(c):
        for name in ("read_file", "render_preview", "list_assets", "list_versions", "export_pdf"):
            assert "não encontrado" in await error(c, name, file_id=f["id"])
        assert "não encontrado" in await error(c, "update_data", file_id=f["id"], revision=1, changes={"prazo": "x"})
        mine = await call(c, "create_file", name="Meu")
        vid = a.get(f"/api/files/{f['id']}").json()["versions"][0]["id"]
        assert "Versão não encontrada" in await error(c, "restore_version", file_id=mine["file_id"], version_id=vid)
    run(b, attack)


def test_sandbox():
    web = Web()

    async def flow(c):
        f = await call(c, "create_file", name="Ataque")
        fid, rev = f["file_id"], f["revision"]

        async def attempt(code):
            return await error(c, "edit_file", file_id=fid, revision=rev,
                               edits=[{"old_text": '#let d = json("dados.json")', "new_text": '#let d = json("dados.json")\n' + code}])
        assert "linha 4" in await attempt('#read("/etc/passwd")')
        await attempt('#read("../../etc/passwd")')
        await attempt('#import "@preview/cetz:0.4.0"')
        start = time.time()
        await attempt("#{ let x = 0; while true { x = calc.rem(x + 1, 7) } }")
        await attempt("#{ let i = 0; let a = \"x\" * 1000; while i < 60 { a = a + a; i += 1 }; a }")
        assert "30 páginas" in await attempt("#for _ in range(40) { pagebreak() }")
        assert time.time() - start < 45
    run(web, flow)


def test_images():
    web = Web()
    f = web.new_file()
    path = f"/api/files/{f['id']}/assets"
    up = lambda name, data: web.http.post(path, files={"image": (name, data)})
    assert up("Logo Ação.png", png()).json()["name"] == "logo-acao.png"
    assert up("x.png", b"<svg onload=alert(1)>").status_code == 400
    assert up("g.png", b"0" * (5 * 1024 * 1024 + 1)).status_code == 413

    async def flow(c):
        rev = (await call(c, "read_file", file_id=f["id"]))["revision"]
        await call(c, "update_data", file_id=f["id"], revision=rev, changes={
            "emitente": {"logo": "logo-acao.png"}, "anexos": [{"titulo": "Croqui", "imagem": "logo-acao.png"}]})
    run(web, flow)
    assert web.post(f"{path}/logo-acao.png/remove").status_code == 409
    copy = web.post(f"/api/files/{f['id']}/duplicate").json()
    assert copy["pages"] == web.get(f"/api/files/{f['id']}").json()["pages"]


def test_trash_search_and_templates():
    web = Web()
    f = web.new_file("Portão 100%")
    web.post("/api/files", name="Outro", template="compacto").raise_for_status()
    assert [x["name"] for x in web.get("/api/files", params={"q": "100%"}).json()] == ["Portão 100%"]
    web.post(f"/api/files/{f['id']}/trash")
    assert web.get(f"/api/files/{f['id']}").status_code == 404
    assert len(web.get("/api/files", params={"trashed": True}).json()) == 1
    web.post(f"/api/files/{f['id']}/untrash")
    assert web.get(f"/api/files/{f['id']}").status_code == 200


def test_account():
    web = Web()
    web.new_file()
    assert web.post("/api/login", email=web.email, password="errada-errada").status_code == 401
    assert web.post("/api/register", email=web.email, password=web.password).status_code == 409
    assert web.get("/api/me/export").content[:2] == b"PK"
    assert web.post("/api/me/delete", confirmation="errada").status_code == 400
    assert web.post("/api/me/delete", confirmation=web.password).status_code == 200
    assert web.get("/api/me").status_code == 401
    assert web.post("/api/login", email=web.email, password=web.password).status_code == 401


def test_api_needs_internal_key():
    assert httpx.get(BASE + "/api/config").status_code == 404


def oauth_client(uris=("http://localhost:9999/cb",)):
    r = httpx.post(BASE + "/oauth/register", json={"client_name": "Cliente de teste", "redirect_uris": list(uris)})
    return r


def start(cid, **over):
    q = {"client_id": cid, "redirect_uri": "http://localhost:1234/cb", "response_type": "code", "state": "s",
         "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", "code_challenge_method": "S256"} | over
    return httpx.get(BASE + "/oauth/authorize", params=q)


def test_oauth_rules():
    web = Web()
    cid = oauth_client().json()["client_id"]
    assert oauth_client(["http://mal.example/cb"]).status_code == 400
    assert oauth_client(["javascript://x"]).status_code == 400
    assert start(cid, redirect_uri="https://mal.example/cb").status_code == 400
    assert "invalid_request" in start(cid, code_challenge_method="plain").headers["location"]
    assert "invalid_target" in start(cid, resource="https://outro.example").headers["location"]
    back = approve(web, str(start(cid).request.url))
    assert back["iss"] == BASE and back["state"] == "s"
    form = {"grant_type": "authorization_code", "client_id": cid, "code": back["code"],
            "redirect_uri": "http://localhost:1234/cb", "code_verifier": "errado"}
    token = lambda **kw: httpx.post(BASE + "/oauth/token", data=form | kw)
    assert token().status_code == 400
    good = token(code_verifier="dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk").json()
    r = httpx.post(BASE + "/oauth/token", data={"grant_type": "refresh_token", "client_id": cid, "refresh_token": good["refresh_token"]})
    assert r.status_code == 200
    # reuso do refresh token derruba a conexão
    again = httpx.post(BASE + "/oauth/token", data={"grant_type": "refresh_token", "client_id": cid, "refresh_token": good["refresh_token"]})
    assert again.status_code == 400 and web.get("/api/grants").json() == []


@pytest.mark.parametrize("url", ["https://localhost/x.json", "https://127.0.0.1/x.json", "https://169.254.169.254/x",
                                 "https://db:5432/x", "https://example.com", "https://[::1]/x"])
def test_cimd_blocks_internal(url):
    assert start(url).status_code == 400


def test_compile_time():
    web = Web()
    times = []
    for i in range(8):
        t = time.time()
        web.new_file(f"T{i}")
        times.append(time.time() - t)
    print("criação + compilação:", [round(t, 2) for t in times])
    assert sorted(times)[-2] < 3


def test_new_file_is_generic_with_logo():
    web = Web()
    f = web.new_file()
    assert [a["name"] for a in web.get(f"/api/files/{f['id']}").json()["assets"]] == ["logo.png"]

    async def flow(c):
        data = (await call(c, "read_file", file_id=f["id"]))["data"]
        assert data["itens"][0]["descricao"] == "Descrição do item" and data["emitente"]["logo"] == "logo.png"
        u = await call(c, "update_data", file_id=f["id"], revision=1, changes={
            "cliente": {"nome": "ACME"}, "validade_dias": 10, "titulo": "Escada", "emitente": {"responsavel": "Fulano", "nome": "Outra"},
            "itens": [{"descricao": "Mesa", "quantidade": "2", "preco_unitario": "10.00"}]})
        assert u["data"]["emitente"]["nome"] == "DCN Engenharia Industrial"
    run(web, flow)


def test_images_by_mcp():
    web, other = Web(), Web()
    f = web.new_file()

    async def flow(c):
        fid = f["id"]
        a = await call(c, "add_image", file_id=fid, name="Fachada.png", data_base64=base64.b64encode(png()).decode())
        assert a["image"] == "fachada.png" and a["revision"] == 2
        link = await call(c, "create_upload_link", file_id=fid)
        url = link["url"]
        assert "Enviar imagem" in httpx.get(url).text
        r = httpx.post(url, files={"image": ("Croqui.png", png())}).json()
        assert r == {"name": "croqui.png", "path": "imagens/croqui.png", "revision": 3}
        assert "Imagem enviada" in httpx.post(url, files={"image": ("a.png", png())}, headers={"Accept": "text/html"}).text
        assert httpx.post(url, files={"image": ("a.png", b"nada")}).status_code == 400
        assert httpx.post(url, files={"image": ("a.png", b"0" * 6_000_000)}).status_code == 413
        assert httpx.post(url + "x", files={"image": ("a.png", png())}).status_code == 404
        assert httpx.get(url.replace("/upload/", "/pdf/")).status_code == 404
        pdf = (await call(c, "export_pdf", file_id=fid))["url"]
        assert httpx.get(pdf.replace("/pdf/", "/upload/")).status_code == 404
        v = await c.call_tool("view_image", {"file_id": fid, "name": "fachada.png"})
        assert base64.b64decode(v.content[1].data) == png()
        u = await call(c, "update_data", file_id=fid, revision=4, changes={"anexos": [{"titulo": "Croqui", "imagem": "croqui.png"}]})
        await call(c, "edit_file", file_id=fid, revision=u["revision"], edits=[
            {"old_text": "// ---------- Anexos ----------", "new_text": '#image("imagens/fachada.png", width: 50%)'}])
        for bad in ("http://example.com/a.png", "https://localhost/a.png", "https://169.254.169.254/a.png", "https://db/a.png", "file:///etc/passwd"):
            assert "baixar a imagem" in await error(c, "add_image", file_id=fid, name="a", url=bad)
        assert "só um" in await error(c, "add_image", file_id=fid, name="a")
        assert "base64" in await error(c, "add_image", file_id=fid, name="a", data_base64="%%%")
        big = await call(c, "add_image", file_id=fid, name="grande", data_base64=base64.b64encode(noise()).decode())
        assert big["image"] == "grande.png"
    run(web, flow)

    async def attack(c):
        for name, kw in (("add_image", {"name": "a", "data_base64": base64.b64encode(png()).decode()}),
                         ("create_upload_link", {}), ("view_image", {"name": "logo.png"})):
            assert "não encontrado" in await error(c, name, file_id=f["id"], **kw)
    run(other, attack)


def noise():
    """PNG de cerca de 4,5 MB, perto do limite."""
    out = io.BytesIO()
    Image.frombytes("RGB", (1250, 1200), os.urandom(1250 * 1200 * 3)).save(out, "PNG")
    assert 4_400_000 < len(out.getvalue()) < 5 * 1024 * 1024
    return out.getvalue()
