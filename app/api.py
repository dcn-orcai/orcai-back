"""API interna usada pelo front. Exige a chave interna em todas as rotas."""
import base64
import hmac
import json
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from . import accounts, files, oauth, security
from .config import settings
from .db import get_db
from .errors import AppError, NotFound
from .models import Grant, User, WebSession


def internal(x_internal_key: Annotated[str, Header()] = "", x_client_ip: Annotated[str, Header()] = ""):
    if not hmac.compare_digest(x_internal_key.encode(), settings.internal_key.encode()):
        raise NotFound()
    return x_client_ip or "?"


router = APIRouter(prefix="/api", dependencies=[Depends(internal)])
IP = Annotated[str, Depends(internal)]
DB = Annotated[Any, Depends(get_db)]


def bearer(authorization: Annotated[str, Header()] = "") -> str:
    return authorization.removeprefix("Bearer ").strip()


def current(db: DB, token: Annotated[str, Depends(bearer)]) -> User:
    user = accounts.session_user(db, token) if token else None
    if not user:
        raise AppError("Faça login para continuar.", 401)
    security.rate_limit(f"web:{user.id}", 400, 60)
    return user


Me = Annotated[User, Depends(current)]


def writing(user: Me):
    security.rate_limit(f"compile:{user.id}", 40, 60)


class Credentials(BaseModel):
    email: str
    password: str


class EmailBody(BaseModel):
    email: str


class ResetBody(BaseModel):
    token: str
    password: str


class DeleteBody(BaseModel):
    confirmation: str


class GoogleBody(BaseModel):
    code: str
    nonce: str


class IdBody(BaseModel):
    id: str


class Decision(BaseModel):
    id: str
    allow: bool


class NewFile(BaseModel):
    name: str
    template: str = "proposta"


class NameBody(BaseModel):
    name: str


# ---------- Conta ----------
@router.get("/config")
def config():
    return {"google": bool(settings.google_client_id), "mcp_url": settings.mcp_url, "templates": files.TEMPLATES,
            "auto_login": {"email": settings.auto_login_email, "password": settings.auto_login_password}
            if settings.auto_login else None}


@router.post("/register")
def register(body: Credentials, db: DB, ip: IP):
    security.rate_limit(f"register:{ip}", 10, 3600)
    return {"token": accounts.open_session(db, accounts.register(db, body.email, body.password))}


@router.post("/login")
def login(body: Credentials, db: DB, ip: IP):
    security.rate_limit(f"login:{ip}", 30, 900)
    security.rate_limit(f"login:{ip}:{body.email.lower()}", 10, 900)
    return {"token": accounts.open_session(db, accounts.login(db, body.email, body.password))}


@router.post("/auto-login")
def auto_login(db: DB):
    if not settings.auto_login:
        raise NotFound()
    return {"token": accounts.open_session(db, accounts.auto_user(db))}


@router.post("/logout")
def logout(db: DB, token: Annotated[str, Depends(bearer)]):
    row = db.get(WebSession, security.digest(token))
    if row:
        db.delete(row)
        db.commit()
    return {}


@router.post("/password/forgot")
def forgot(body: EmailBody, db: DB, ip: IP, tasks: BackgroundTasks):
    security.rate_limit(f"forgot:{ip}", 5, 900)
    security.rate_limit(f"forgot:{body.email.lower()}", 3, 900)
    found = accounts.start_reset(db, body.email)
    if found:
        tasks.add_task(accounts.send_reset, *found)
    return {}


@router.post("/password/reset")
def reset(body: ResetBody, db: DB, ip: IP):
    security.rate_limit(f"reset:{ip}", 10, 900)
    accounts.finish_reset(db, body.token, body.password)
    return {}


@router.get("/me")
def me(user: Me):
    return {"email": user.email, "has_password": user.password_hash is not None}


@router.get("/me/export")
def export(user: Me, db: DB):
    security.rate_limit(f"export:{user.id}", 5, 600)
    return Response(files.export_account(db, user), media_type="application/zip", headers={"X-Filename": "orcai-meus-dados"})


@router.post("/me/delete")
def delete_account(body: DeleteBody, user: Me, db: DB):
    security.rate_limit(f"delete:{user.id}", 10, 900)
    if user.password_hash:
        if not security.check_password(user.password_hash, body.confirmation):
            raise AppError("Senha incorreta.")
    elif body.confirmation.strip().lower() != user.email:
        raise AppError("Digite o e-mail da conta para confirmar.")
    db.delete(user)  # o banco apaga o resto em cascata
    db.commit()
    return {}


# ---------- Google ----------
def google_redirect():
    return f"{settings.front_url}/google/retorno"


@router.get("/google/url")
def google_url(state: str, nonce: str):
    if not settings.google_client_id:
        raise NotFound()
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.google_client_id, "redirect_uri": google_redirect(), "response_type": "code",
        "scope": "openid email", "state": state, "nonce": nonce, "prompt": "select_account"})}


@router.post("/google/login")
def google_login(body: GoogleBody, db: DB):
    failed = AppError("Não foi possível entrar com o Google. Tente de novo.", 401)
    try:
        r = httpx.post("https://oauth2.googleapis.com/token", timeout=10, data={
            "code": body.code, "client_id": settings.google_client_id, "grant_type": "authorization_code",
            "client_secret": settings.google_client_secret, "redirect_uri": google_redirect()})
        part = r.json()["id_token"].split(".")[1]
        # O token veio direto do Google por TLS: a assinatura não precisa ser conferida (OIDC 3.1.3.7).
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (httpx.HTTPError, KeyError, ValueError, IndexError):
        raise failed
    if (claims.get("aud") != settings.google_client_id or claims.get("nonce") != body.nonce
            or claims.get("iss") not in ("https://accounts.google.com", "accounts.google.com")
            or claims.get("email_verified") is not True):
        raise failed
    return {"token": accounts.open_session(db, accounts.google_user(db, claims["sub"], claims["email"]))}


# ---------- Clientes MCP ----------
@router.get("/grants")
def grants(user: Me, db: DB):
    rows = db.scalars(select(Grant).where(Grant.user_id == user.id).order_by(Grant.created_at.desc()))
    return [{"id": str(g.id), "name": g.client_name, "created_at": g.created_at, "last_used_at": g.last_used_at}
            for g in rows]


@router.post("/grants/revoke")
def revoke(body: IdBody, user: Me, db: DB):
    oauth.revoke_grant(db, user, files._uuid(body.id, "Conexão não encontrada."))
    return {}


@router.get("/oauth/request/{request_id}")
def oauth_request(request_id: str, user: Me, db: DB):
    pending, client = oauth.pending_request(db, request_id)
    return {"name": client.name, "redirect_uri": pending.redirect_uri,
            "identity": client.client_id if client.client_id.startswith("https://") else None}


@router.post("/oauth/decision")
def oauth_decision(body: Decision, user: Me, db: DB):
    return {"url": oauth.decide(db, user, body.id, body.allow)}


# ---------- Arquivos ----------
def view(f):
    return {"id": str(f.id), "name": f.name, "revision": f.revision, "pages": f.page_count, "template": f.template,
            "updated_at": f.updated_at, "deleted_at": f.deleted_at}


def act(user: User) -> files.Actor:
    return files.Actor(user.id)


@router.get("/files")
def list_files(user: Me, db: DB, q: str = "", trashed: bool = False):
    return [view(f) for f in files.list_files(db, act(user), q, trashed)]


@router.post("/files", dependencies=[Depends(writing)])
def create(body: NewFile, user: Me, db: DB):
    return view(files.create(db, act(user), body.name, body.template))


@router.get("/files/{fid}")
def read(fid: str, user: Me, db: DB):
    f = files.get(db, act(user), fid)
    return view(f) | {"assets": files.list_assets(db, f), "versions": [
        {"id": str(v.id), "name": v.name, "revision": v.revision, "origin": v.origin, "created_at": v.created_at}
        for v in files.list_versions(db, act(user), fid)]}


@router.get("/files/{fid}/state")
def state(fid: str, user: Me, db: DB):
    f = files.get(db, act(user), fid)
    return {"revision": f.revision, "pages": f.page_count}


@router.post("/files/{fid}/rename")
def rename(fid: str, body: NameBody, user: Me, db: DB):
    return view(files.rename(db, act(user), fid, body.name))


@router.post("/files/{fid}/duplicate", dependencies=[Depends(writing)])
def duplicate(fid: str, user: Me, db: DB):
    return view(files.duplicate(db, act(user), fid))


@router.post("/files/{fid}/trash")
def trash(fid: str, user: Me, db: DB):
    files.trash(db, act(user), fid)
    return {}


@router.post("/files/{fid}/untrash")
def untrash(fid: str, user: Me, db: DB):
    files.untrash(db, act(user), fid)
    return {}


@router.post("/files/{fid}/purge")
def purge(fid: str, user: Me, db: DB):
    files.purge(db, act(user), fid)
    return {}


@router.post("/files/{fid}/assets", dependencies=[Depends(writing)])
def add_asset(fid: str, user: Me, db: DB, image: UploadFile):
    content = image.file.read(settings.max_image_bytes + 1)
    return {"name": files.add_asset(db, act(user), fid, image.filename or "imagem", content)}


@router.post("/files/{fid}/assets/{name}/remove", dependencies=[Depends(writing)])
def remove_asset(fid: str, name: str, user: Me, db: DB):
    files.remove_asset(db, act(user), fid, name)
    return {}


@router.post("/files/{fid}/versions")
def save_version(fid: str, body: NameBody, user: Me, db: DB):
    files.save_version(db, act(user), fid, body.name)
    return {}


@router.post("/files/{fid}/versions/restore", dependencies=[Depends(writing)])
def restore(fid: str, body: IdBody, user: Me, db: DB):
    files.restore_version(db, act(user), fid, body.id)
    return {}


@router.get("/files/{fid}/pages/{n}")
def page(fid: str, n: int, user: Me, db: DB):
    pages = files.render_of(db, files.get(db, act(user), fid)).pages
    if not 1 <= n <= len(pages):
        raise NotFound()
    return Response(pages[n - 1], media_type="image/png")


@router.get("/files/{fid}/pdf")
def pdf(fid: str, user: Me, db: DB):
    f = files.get(db, act(user), fid)
    return Response(files.render_of(db, f).pdf, media_type="application/pdf", headers={"X-Filename": files.slug(f.name)})


@router.get("/files/{fid}/source")
def source(fid: str, user: Me, db: DB):
    f = files.get(db, act(user), fid)
    return Response(files.source_zip(db, f), media_type="application/zip", headers={"X-Filename": files.slug(f.name)})
