import asyncio
import contextlib
import logging
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from mcp.server.transport_security import TransportSecuritySettings

from . import api, files, oauth, security, upload
from .config import settings
from .db import Session, get_db
from .errors import AppError, NotFound
from .mcp_server import mcp
from .models import File

log = logging.getLogger("orcai")


def daily():
    with Session() as db:
        files.purge_expired(db)
        oauth.cleanup(db)


async def daily_loop():
    while True:
        try:
            await asyncio.to_thread(daily)
        except Exception:
            log.exception("falha na limpeza diária")
        await asyncio.sleep(24 * 3600)


# Cria o app MCP antes do lifespan: é ele que cria o session_manager.
mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=8_000_000, transport_security=TransportSecuritySettings(
    allowed_hosts=[urlsplit(settings.public_url).netloc], allowed_origins=[settings.public_url, settings.front_url]))


@contextlib.asynccontextmanager
async def lifespan(_):
    task = asyncio.create_task(daily_loop())
    async with mcp.session_manager.run():
        yield
    task.cancel()


app = FastAPI(title="Orçaí", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(oauth.router)
app.include_router(api.router)
app.include_router(upload.router)


@app.exception_handler(AppError)
def app_error(_: Request, e: AppError):
    return JSONResponse({"error": e.message}, e.status)


@app.exception_handler(oauth.OAuthError)
def oauth_error(_: Request, e: oauth.OAuthError):
    return JSONResponse({"error": e.error, "error_description": e.description}, e.status, headers=oauth.CORS)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if settings.environment == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/pdf/{token}")
def shared_pdf(token: str, db=Depends(get_db)):
    file_id = security.unsign(token)
    f = db.get(File, files._uuid(file_id, "O link venceu.")) if file_id else None
    if not f or f.deleted_at:
        raise NotFound("O link venceu ou é inválido. Peça outro ao seu cliente de IA.")
    return Response(files.render_of(db, f).pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{files.slug(f.name)}.pdf"', "Cache-Control": "private, no-store"})


# Responde em /mcp. Fica por último porque captura o resto das rotas.
app.mount("/", mcp_app)
