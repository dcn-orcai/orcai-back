"""Servidor de autorização OAuth 2.1 para clientes MCP.

Clientes se identificam por Client ID Metadata Document (CIMD). O registro dinâmico (DCR)
continua disponível para clientes mais antigos. PKCE S256 é obrigatório.
"""
import base64
import hashlib
import hmac
import json
import re
import time
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Body, Depends, Form, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import delete, select

from . import safefetch, security
from .config import settings
from .db import get_db
from .errors import NotFound
from .models import Grant, OAuthClient, OAuthCode, OAuthRequest, OAuthToken, User, now

router = APIRouter()
SCOPE = "orcamentos"
ACCESS_SECONDS = 3600
REFRESH_DAYS = 60
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
CORS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}
CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")


class OAuthError(Exception):
    def __init__(self, error: str, description: str, status=400):
        self.error, self.description, self.status = error, description, status


# ---------- Metadados ----------
def resource_metadata():
    return JSONResponse({
        "resource": settings.mcp_url, "authorization_servers": [settings.public_url], "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"], "resource_name": "Orçaí",
    }, headers={"Access-Control-Allow-Origin": "*"})


router.get("/.well-known/oauth-protected-resource/mcp")(resource_metadata)
router.get("/.well-known/oauth-protected-resource")(resource_metadata)


@router.get("/.well-known/oauth-authorization-server")
def server_metadata():
    base = settings.public_url
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }, headers={"Access-Control-Allow-Origin": "*"})


@router.options("/oauth/{path:path}")
@router.options("/.well-known/{path:path}")
def preflight(path: str):
    return PlainTextResponse("", headers={
        "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version"})


# ---------- Clientes ----------
def check_redirect(uri) -> str:
    if not isinstance(uri, str) or len(uri) > 2000:
        raise OAuthError("invalid_redirect_uri", "redirect_uri inválida.")
    u = urlsplit(uri)
    scheme = u.scheme.lower()
    web = scheme == "https" or (scheme == "http" and u.hostname in LOOPBACK)
    native = "." in scheme or scheme in {"cursor", "vscode", "vscode-insiders", "claude"}
    if u.fragment or u.username or not ((web and u.hostname) or native):
        raise OAuthError("invalid_redirect_uri", "Use HTTPS, um endereço local ou um esquema de aplicativo.")
    return uri


def same_redirect(registered: str, given: str) -> bool:
    if registered == given:
        return True
    a, b = urlsplit(registered), urlsplit(given)  # RFC 8252: em endereço local, a porta pode mudar
    return (a.scheme == b.scheme == "http" and a.hostname in LOOPBACK and a.hostname == b.hostname
            and (a.path, a.query) == (b.path, b.query) and not b.username and not b.fragment)


def client_fields(doc: dict) -> tuple[str, list[str]]:
    uris = doc.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= 20:
        raise OAuthError("invalid_redirect_uri", "redirect_uris é obrigatório.")
    name = doc.get("client_name")
    name = " ".join(name.split())[:120] if isinstance(name, str) else ""
    return name or "Cliente MCP", [check_redirect(u) for u in uris]


def fetch_metadata(url: str) -> dict:
    bad = OAuthError("invalid_client", "Não foi possível ler os metadados do cliente.")
    try:
        if urlsplit(url).path in ("", "/") or urlsplit(url).fragment:
            raise bad
        doc = json.loads(safefetch.fetch(url, 32_768, "application/json"))
    except (safefetch.FetchError, ValueError):
        raise bad
    if not isinstance(doc, dict) or doc.get("client_id") != url or not doc.get("client_name"):
        raise bad
    return doc


def load_client(db, client_id: str) -> OAuthClient:
    if not client_id or len(client_id) > 2000:
        raise OAuthError("invalid_client", "client_id inválido.")
    client = db.get(OAuthClient, client_id)
    if client_id.startswith("https://"):
        if client and client.fetched_at > now() - timedelta(hours=1):
            return client
        name, uris = client_fields(fetch_metadata(client_id))
        client = db.merge(OAuthClient(client_id=client_id, name=name, redirect_uris=uris, fetched_at=now()))
        db.commit()
    if not client:
        raise OAuthError("invalid_client", "Cliente não registrado.", 401)
    return client


@router.post("/oauth/register")
def register_endpoint(request: Request, doc: dict = Body(), db=Depends(get_db)):
    security.rate_limit(f"dcr:{request.client.host}", 30, 3600)
    name, uris = client_fields(doc)
    client = OAuthClient(client_id="dcr_" + security.new_token(), name=name, redirect_uris=uris)
    db.add(client)
    db.commit()
    return JSONResponse({
        "client_id": client.client_id, "client_id_issued_at": int(time.time()), "client_name": name,
        "redirect_uris": uris, "token_endpoint_auth_method": "none", "scope": SCOPE,
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
    }, 201, headers=CORS)


# ---------- Autorização ----------
def back_to_client(redirect_uri: str, state: str | None, **params) -> str:
    params |= {"iss": settings.public_url}
    if state is not None:
        params["state"] = state
    return redirect_uri + ("&" if "?" in redirect_uri else "?") + urlencode(params)


def good_resource(resource: str | None) -> bool:
    return resource is None or resource.rstrip("/") in (settings.mcp_url, settings.public_url)


@router.get("/oauth/authorize")
def authorize(request: Request, db=Depends(get_db)):
    q = request.query_params
    security.rate_limit(f"authorize:{request.client.host}", 60, 300)
    client = load_client(db, q.get("client_id", ""))
    uri, state = q.get("redirect_uri", ""), q.get("state")
    if not any(same_redirect(r, uri) for r in client.redirect_uris):
        raise OAuthError("invalid_request", "A redirect_uri não pertence a este cliente.")

    def reject(error, text):
        return RedirectResponse(back_to_client(uri, state, error=error, error_description=text), 302)

    if q.get("response_type") != "code":
        return reject("unsupported_response_type", "Use response_type=code.")
    if q.get("code_challenge_method") != "S256" or not CHALLENGE.match(q.get("code_challenge", "")):
        return reject("invalid_request", "PKCE S256 obrigatorio.")
    if not good_resource(q.get("resource")):
        return reject("invalid_target", "Recurso desconhecido.")
    if len(state or "") > 4000:
        raise OAuthError("invalid_request", "state longo demais.")
    db.execute(delete(OAuthRequest).where(OAuthRequest.expires_at < now()))
    pending = OAuthRequest(id=security.new_token(), client_id=client.client_id, redirect_uri=uri, state=state,
                           code_challenge=q["code_challenge"], expires_at=now() + timedelta(minutes=15))
    db.add(pending)
    db.commit()
    return RedirectResponse(f"{settings.front_url}/autorizar?pedido={pending.id}", 302)


def pending_request(db, request_id: str, lock=False) -> tuple[OAuthRequest, OAuthClient]:
    query = select(OAuthRequest).where(OAuthRequest.id == request_id, OAuthRequest.expires_at > now())
    pending = db.scalar(query.with_for_update() if lock else query)
    client = db.get(OAuthClient, pending.client_id) if pending else None
    if not client:
        raise NotFound("O pedido de acesso venceu. Conecte de novo pelo seu cliente de IA.")
    return pending, client


def decide(db, user: User, request_id: str, allow: bool) -> str:
    """Registra a decisão e retorna o endereço de volta ao cliente."""
    pending, client = pending_request(db, request_id, lock=True)
    uri, state = pending.redirect_uri, pending.state
    if allow:
        code = security.new_token()
        grant = Grant(user_id=user.id, client_id=client.client_id, client_name=client.name, resource=settings.mcp_url)
        db.add(grant)
        db.flush()
        db.add(OAuthCode(code_hash=security.digest(code), grant_id=grant.id, redirect_uri=uri,
                         code_challenge=pending.code_challenge, expires_at=now() + timedelta(minutes=2)))
        target = back_to_client(uri, state, code=code)
    else:
        target = back_to_client(uri, state, error="access_denied")
    db.delete(pending)
    db.commit()
    return target


# ---------- Tokens ----------
def issue(db, grant: Grant) -> JSONResponse:
    access, refresh = security.new_token(), security.new_token()
    db.add(OAuthToken(token_hash=security.digest(access), grant_id=grant.id, kind="access",
                      expires_at=now() + timedelta(seconds=ACCESS_SECONDS)))
    db.add(OAuthToken(token_hash=security.digest(refresh), grant_id=grant.id, kind="refresh",
                      expires_at=now() + timedelta(days=REFRESH_DAYS)))
    db.commit()
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS,
                         "refresh_token": refresh, "scope": SCOPE}, headers=CORS)


@router.post("/oauth/token")
def token(request: Request, grant_type: str = Form(""), client_id: str = Form(""), code: str = Form(""),
          redirect_uri: str = Form(""), code_verifier: str = Form(""), refresh_token: str = Form(""),
          resource: str | None = Form(None), db=Depends(get_db)):
    security.rate_limit(f"token:{request.client.host}", 300, 300)
    if not good_resource(resource):
        raise OAuthError("invalid_target", "Recurso desconhecido.")
    invalid = OAuthError("invalid_grant", "O código ou token é inválido ou venceu.")
    if grant_type == "authorization_code":
        row = db.scalar(select(OAuthCode).where(OAuthCode.code_hash == security.digest(code)).with_for_update())
    elif grant_type == "refresh_token":
        row = db.scalar(select(OAuthToken).where(OAuthToken.token_hash == security.digest(refresh_token),
                                                 OAuthToken.kind == "refresh").with_for_update())
    else:
        raise OAuthError("unsupported_grant_type", "Tipo de grant sem suporte.")
    grant = db.get(Grant, row.grant_id) if row else None
    if not grant or grant.client_id != client_id:
        raise invalid
    if row.used_at:  # reuso: pode ser roubo, então o acesso inteiro cai
        db.delete(grant)
        db.commit()
        raise invalid
    if row.expires_at < now():
        raise invalid
    if grant_type == "authorization_code":
        challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).decode().rstrip("=")
        if row.redirect_uri != redirect_uri or not hmac.compare_digest(challenge, row.code_challenge):
            raise invalid
    row.used_at = now()
    return issue(db, grant)


@router.post("/oauth/revoke")
def revoke(token: str = Form(""), db=Depends(get_db)):
    row = db.get(OAuthToken, security.digest(token))
    if row:
        db.execute(delete(Grant).where(Grant.id == row.grant_id))
        db.commit()
    return JSONResponse({}, headers=CORS)


def verify(db, token: str) -> tuple[Grant, OAuthToken] | None:
    row = db.execute(select(Grant, OAuthToken).join(OAuthToken, OAuthToken.grant_id == Grant.id).where(
        OAuthToken.token_hash == security.digest(token), OAuthToken.kind == "access", OAuthToken.expires_at > now(),
        Grant.resource == settings.mcp_url)).first()
    if not row:
        return None
    grant, tok = row
    if not grant.last_used_at or grant.last_used_at < now() - timedelta(minutes=1):
        grant.last_used_at = now()
        db.commit()
    return grant, tok


def cleanup(db):
    old = now() - timedelta(days=1)
    db.execute(delete(OAuthToken).where(OAuthToken.expires_at < old))
    db.execute(delete(OAuthCode).where(OAuthCode.expires_at < old))
    # Conexões sem nenhum token não servem mais.
    db.execute(delete(Grant).where(Grant.created_at < old, Grant.id.not_in(select(OAuthToken.grant_id))))
    db.execute(delete(OAuthClient).where(OAuthClient.fetched_at < now() - timedelta(days=90),
                                         OAuthClient.client_id.not_in(select(Grant.client_id))))
    db.commit()


def revoke_grant(db, user: User, grant_id):
    result = db.execute(delete(Grant).where(Grant.id == grant_id, Grant.user_id == user.id))
    db.commit()
    if not result.rowcount:
        raise NotFound("Conexão não encontrada.")
