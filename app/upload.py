"""Envio de imagem por link temporário, criado pelo cliente MCP."""
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from . import files, security
from .config import settings
from .db import Session, get_db
from .errors import AppError, NotFound

router = APIRouter()
MINUTES = 15
PAGE = """<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Enviar imagem — Orçaí</title><body style="font:16px/1.5 Arial,sans-serif;max-width:420px;margin:48px auto;padding:0 20px;color:#222">
<h1 style="font-size:24px">Enviar imagem</h1>{body}</body></html>"""
FORM = """<form method="post" enctype="multipart/form-data"><p><input type="file" name="image" required
accept="image/png,image/jpeg,image/webp,image/gif"></p><p>PNG, JPEG, WebP ou GIF, até 5 MB.</p>
<button style="background:#2b2b2b;color:#fff;border:0;padding:12px 18px;font:bold 15px Arial">Enviar</button></form>"""


def make_link(actor: files.Actor, file_id) -> str:
    return f"{settings.public_url}/upload/{security.sign(f'upload|{actor.user_id}|{file_id}|{actor.client}', MINUTES * 60)}"


def open_link(token: str) -> tuple[files.Actor, str]:
    parts = (security.unsign(token) or "").split("|", 3)
    if len(parts) != 4 or parts[0] != "upload":
        raise NotFound("O link venceu ou é inválido. Peça outro ao seu cliente de IA.")
    return files.Actor(uuid.UUID(parts[1]), parts[3]), parts[2]


def html(body: str):
    return HTMLResponse(PAGE.replace("{body}", body), headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


def check_size(request: Request):
    """Recusa pelo tamanho antes de ler o corpo."""
    size = request.headers.get("content-length", "")
    if not size.isdigit() or int(size) > settings.max_image_bytes + 100_000:
        raise AppError("A imagem passa do limite de 5 MB.", 413)


@router.get("/upload/{token}")
def page(token: str, db=Depends(get_db)):
    actor, file_id = open_link(token)
    files.get(db, actor, file_id)
    return html(FORM)


@router.post("/upload/{token}")
async def receive(token: str, request: Request):
    actor, file_id = open_link(token)
    check_size(request)
    async with request.form(max_files=1, max_fields=1) as form:
        image = form.get("image")
        if not hasattr(image, "file"):
            raise AppError("Envie a imagem no campo image.")
        name, content = image.filename or "imagem", await image.read()

    def save():
        security.rate_limit(f"compile:{actor.user_id}", 40, 60)
        with Session() as db:
            saved = files.add_asset(db, actor, file_id, name, content)
            return saved, files.get(db, actor, file_id).revision
    saved, revision = await run_in_threadpool(save)
    if "text/html" in request.headers.get("accept", ""):
        return html(f"<p>Imagem enviada: <b>{saved}</b>.</p><p>Volte ao seu cliente de IA. Você já pode fechar esta página.</p>")
    return JSONResponse({"name": saved, "path": f"imagens/{saved}", "revision": revision})
