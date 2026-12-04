"""Servidor MCP. Cada ferramenta só traduz a chamada para as regras de app/files.py."""
import base64
import binascii
import inspect
import uuid
from typing import Any

import anyio
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from . import files, oauth, safefetch, security, upload
from .config import settings
from .db import Session
from .document import Orcamento
from .errors import AppError

INSTRUCTIONS = """Orçaí: orçamentos comerciais (propostas de preço) em Typst.

Cada arquivo tem duas partes:
- dados.json: o conteúdo. Mude com update_data.
- main.typ: o design. Mude com edit_file. Ele lê os dados com json("dados.json") e calcula subtotais e total.

Fluxo: list_files ou create_file -> read_file -> update_data ou edit_file -> render_preview para conferir.
Toda edição exige o número da revisão atual. Se a compilação falhar, nada é salvo e o erro traz a linha.
Imagens: use add_image com uma URL pública ou base64. Para um arquivo do computador da pessoa, use
create_upload_link e envie com curl (ou peça para a pessoa abrir o link). view_image mostra uma imagem.
Para usar: emitente.logo ou anexos (update_data), ou image("imagens/<nome>") no Typst (edit_file).
Todo envio de imagem cria uma revisão nova: use a revisão retornada na próxima edição.
Nunca calcule totais nos dados: o código Typst calcula. Não invente preços nem dados do cliente: pergunte.
"""


class Verifier:
    async def verify_token(self, token: str) -> AccessToken | None:
        def check():
            with Session() as db:
                found = oauth.verify(db, token)
                if not found:
                    return None
                grant, tok = found
                return AccessToken(token=token, client_id=grant.client_id, scopes=[oauth.SCOPE],
                                   expires_at=int(tok.expires_at.timestamp()), resource=settings.mcp_url,
                                   subject=str(grant.user_id),
                                   claims={"iss": settings.public_url, "name": grant.client_name})
        return await anyio.to_thread.run_sync(check)


mcp = MCPServer(
    "orcai", title="Orçaí", instructions=INSTRUCTIONS, version="0.1.0", token_verifier=Verifier(),
    auth=AuthSettings(issuer_url=settings.public_url, resource_server_url=settings.mcp_url,
                      required_scopes=[oauth.SCOPE], validate_token_resource=True),
)


def tool(read_only=False, **kw):
    """Registra a ferramenta com banco, dono e limite de uso resolvidos."""
    def wrap(fn):
        async def run(**kwargs):
            access = get_access_token()
            if not access or not access.subject:
                raise ToolError("Sem autorização.")
            actor = files.Actor(uuid.UUID(access.subject), f"MCP: {(access.claims or {}).get('name', '')}")

            def work():
                security.rate_limit(f"mcp:{actor.user_id}", 120, 60)
                if not read_only:
                    security.rate_limit(f"compile:{actor.user_id}", 40, 60)
                with Session() as db:
                    return fn(db, actor, **kwargs)
            try:
                return await anyio.to_thread.run_sync(work)
            except AppError as e:
                raise ToolError(e.message)

        # db e actor são internos: não entram no esquema da ferramenta.
        sig = inspect.signature(fn)
        run.__signature__ = sig.replace(parameters=list(sig.parameters.values())[2:])
        run.__annotations__ = dict(fn.__annotations__)
        run.__name__ = fn.__name__
        mcp.add_tool(run, name=fn.__name__, description=inspect.getdoc(fn), annotations=ToolAnnotations(
            read_only_hint=read_only, destructive_hint=False, open_world_hint=False), **kw)
        return fn
    return wrap


def summary(file) -> dict[str, Any]:
    return {"file_id": str(file.id), "name": file.name, "revision": file.revision, "pages": file.page_count,
            "updated_at": file.updated_at.isoformat(), "web_url": f"{settings.front_url}/arquivos/{file.id}"}


@tool(read_only=True)
def list_files(db, actor, search: str = "") -> dict[str, Any]:
    """Lista os arquivos (orçamentos) do usuário. `search` filtra pelo nome."""
    return {"files": [summary(f) for f in files.list_files(db, actor, search)]}


@tool()
def create_file(db, actor, name: str, template: str = "proposta") -> dict[str, Any]:
    """Cria um arquivo. Templates: "proposta" (com capa, padrão) e "compacto" (sem capa).
    O documento nasce com a logo, o nome da empresa e textos genéricos. Troque todos com update_data."""
    return summary(files.create(db, actor, name, template))


@tool(read_only=True)
def read_file(db, actor, file_id: str) -> dict[str, Any]:
    """Retorna o código Typst (source), os dados (data), o esquema dos dados e o número da revisão."""
    f = files.get(db, actor, file_id)
    return summary(f) | {"source": f.source, "data": f.data, "data_schema": Orcamento.model_json_schema()}


class Edit(BaseModel):
    old_text: str
    new_text: str


@tool()
def edit_file(db, actor, file_id: str, revision: int, edits: list[Edit]) -> dict[str, Any]:
    """Troca trechos do código Typst (design). Cada old_text deve aparecer exatamente 1 vez.
    As edições valem juntas: ou todas entram, ou nenhuma. Envie a revisão atual."""
    return summary(files.edit_source(db, actor, file_id, revision, [(e.old_text, e.new_text) for e in edits]))


@tool()
def update_data(db, actor, file_id: str, revision: int, changes: dict[str, Any]) -> dict[str, Any]:
    """Atualiza os dados do orçamento. `changes` é um JSON Merge Patch: envie só o que muda.
    null apaga o campo. Listas (como itens) são trocadas inteiras. Envie preços como texto: "1709.40".
    Exemplo: {"cliente": {"nome": "ACME"}, "itens": [{"descricao": "Item", "quantidade": "2",
    "unidade": "un", "preco_unitario": "350.00", "desconto": {"tipo": "percentual", "valor": "5"}}]}
    Veja todos os campos em data_schema, no retorno de read_file."""
    f = files.update_data(db, actor, file_id, revision, changes)
    return summary(f) | {"data": f.data}


@tool(read_only=True, structured_output=False)
def render_preview(db, actor, file_id: str, pages: list[int] | None = None) -> list[Any]:
    """Retorna a imagem de cada página da revisão atual. `pages` escolhe páginas (a primeira é 1)."""
    f = files.get(db, actor, file_id)
    images = files.render_of(db, f).pages
    wanted = sorted(set(pages)) if pages else range(1, len(images) + 1)
    if any(not 1 <= p <= len(images) for p in wanted):
        raise AppError(f"O arquivo tem {len(images)} página(s).")
    return [f"Revisão {f.revision}, {len(images)} página(s)."] + [
        Image(data=images[p - 1], format="png") for p in wanted]


@tool(read_only=True)
def list_assets(db, actor, file_id: str) -> dict[str, Any]:
    """Lista as imagens do arquivo. No Typst, use image("imagens/<nome>"). O logotipo vai em emitente.logo."""
    return {"assets": files.list_assets(db, files.get(db, actor, file_id))}


@tool()
def add_image(db, actor, file_id: str, name: str, url: str | None = None, data_base64: str | None = None) -> dict[str, Any]:
    """Adiciona uma imagem ao arquivo (PNG, JPEG, WebP ou GIF, até 5 MB). Envie só um: `url` (HTTPS público)
    ou `data_base64`. `name` é o nome desejado, por exemplo "foto.png". O retorno traz o nome final e a
    nova revisão. Para arquivos do computador, prefira create_upload_link."""
    if bool(url) == bool(data_base64):
        raise AppError("Envie só um: url ou data_base64.")
    if url:
        try:
            content = safefetch.fetch(url, settings.max_image_bytes, "image/*", redirects=3, seconds=20)
        except safefetch.FetchError:
            raise AppError("Não foi possível baixar a imagem. Use um endereço HTTPS público que abra a imagem, de até 5 MB.")
    else:
        try:
            content = base64.b64decode(data_base64.split(",", 1)[-1], validate=True)
        except (binascii.Error, ValueError):
            raise AppError("O base64 é inválido.")
    saved = files.add_asset(db, actor, file_id, name, content)
    return summary(files.get(db, actor, file_id)) | {"image": saved, "path": f"imagens/{saved}"}


@tool(read_only=True)
def create_upload_link(db, actor, file_id: str) -> dict[str, Any]:
    """Cria um link de 15 minutos para enviar imagens do computador. Se você roda comandos, use o campo `command`.
    Se não, peça para a pessoa abrir `url` no navegador. Depois, veja o resultado com list_assets."""
    link = upload.make_link(actor, files.get(db, actor, file_id).id)
    return {"url": link, "command": f'curl -F "image=@CAMINHO_DA_IMAGEM" "{link}"', "expires_in_seconds": upload.MINUTES * 60}


@tool(read_only=True, structured_output=False)
def view_image(db, actor, file_id: str, name: str) -> list[Any]:
    """Mostra uma imagem do arquivo, para você ver o conteúdo."""
    mime, content = files.asset_content(db, actor, file_id, name)
    return [name, Image(data=content, format=mime.split("/")[1])]


@tool()
def save_version(db, actor, file_id: str, name: str) -> dict[str, Any]:
    """Salva o estado atual como uma versão com nome."""
    v = files.save_version(db, actor, file_id, name)
    return {"version_id": str(v.id), "name": v.name, "revision": v.revision}


@tool(read_only=True)
def list_versions(db, actor, file_id: str) -> dict[str, Any]:
    """Lista as versões: as com nome e as automáticas (uma por alteração)."""
    return {"versions": [{"version_id": str(v.id), "name": v.name, "revision": v.revision, "origin": v.origin,
                          "created_at": v.created_at.isoformat()} for v in files.list_versions(db, actor, file_id)]}


@tool()
def restore_version(db, actor, file_id: str, version_id: str) -> dict[str, Any]:
    """Restaura uma versão. O estado atual continua na lista de versões."""
    return summary(files.restore_version(db, actor, file_id, version_id))


@tool(read_only=True)
def export_pdf(db, actor, file_id: str) -> dict[str, Any]:
    """Retorna um link do PDF atual. O link vale 15 minutos e abre sem login."""
    f = files.get(db, actor, file_id)
    return {"url": f"{settings.public_url}/pdf/{security.sign(str(f.id), 900)}", "expires_in_seconds": 900}
