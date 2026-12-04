"""Regras de negócio dos arquivos. A web e o MCP usam este módulo (RNF-27)."""
import io
import json
import re
import unicodedata
import uuid
import warnings
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import delete, func, select

from . import document
from .compiler import compile_document
from .config import settings
from .errors import AppError, NotFound
from .models import Audit, Blob, File, Render, User, Version, now

TEMPLATES = {
    "proposta": "Proposta com capa, diferenciais e seções numeradas (padrão).",
    "compacto": "Proposta curta, sem capa.",
}
MAX_SOURCE = 200_000
MAX_DATA = 500_000
IMAGE_FORMATS = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"),
                 "WEBP": ("webp", "image/webp"), "GIF": ("gif", "image/gif")}


@dataclass
class Actor:
    """Quem faz a alteração: a pessoa e o cliente (web ou cliente MCP)."""
    user_id: uuid.UUID
    client: str = "web"


def clean_name(name: str, what="nome") -> str:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 120:
        raise AppError(f"O {what} deve ter de 1 a 120 caracteres.")
    return name


def _uuid(value, message) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise NotFound(message)


def _state(trashed: bool):
    return File.deleted_at.isnot(None) if trashed else File.deleted_at.is_(None)


def get(db, actor: Actor, file_id, lock=False, trashed=False) -> File:
    query = select(File).where(File.id == _uuid(file_id, "Arquivo não encontrado."),
                               File.user_id == actor.user_id, _state(trashed))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    file = db.scalar(query)
    if not file:
        raise NotFound("Arquivo não encontrado.")
    return file


def list_files(db, actor: Actor, search="", trashed=False) -> list[File]:
    query = select(File).where(File.user_id == actor.user_id, _state(trashed))
    if search.strip():
        query = query.where(File.name.icontains(search.strip(), autoescape=True))
    return list(db.scalars(query.order_by(File.updated_at.desc())))


def audit(db, actor: Actor, action: str, file: File | None = None):
    db.add(Audit(user_id=actor.user_id, client=actor.client[:200], action=action,
                 file_id=file.id if file else None, revision=file.revision if file else None))


def _contents(db, file_id, assets: dict) -> dict[str, bytes]:
    if not assets:
        return {}
    ids = [uuid.UUID(i) for i in assets.values()]
    rows = db.execute(select(Blob.id, Blob.content).where(Blob.file_id == file_id, Blob.id.in_(ids)))
    by_id = {str(i): c for i, c in rows}
    return {name: by_id[i] for name, i in assets.items()}


def _snapshot(file: File, origin: str, name=None) -> Version:
    return Version(file_id=file.id, revision=file.revision, name=name, origin=origin[:200], source=file.source,
                   data=file.data, assets=file.assets, created_at=now())


def _apply(db, actor: Actor, file: File, action: str, *, source=None, data=None, assets=None) -> File:
    """Compila o novo estado. Só salva se a compilação der certo (RF-21 a RF-23, RF-27)."""
    source = file.source if source is None else source
    data = file.data if data is None else data
    assets = file.assets if assets is None else assets
    if len(source) > MAX_SOURCE:
        raise AppError(f"O código passa do limite de {MAX_SOURCE} caracteres.")
    if len(json.dumps(data)) > MAX_DATA:
        raise AppError("Os dados passam do limite de tamanho.")
    pdf, pages = compile_document(source, data, _contents(db, file.id, assets))
    file.source, file.data, file.assets = source, data, dict(assets)
    file.revision += 1
    file.page_count, file.updated_at = len(pages), now()
    db.merge(Render(file_id=file.id, revision=file.revision, pdf=pdf, pages=pages))
    db.add(_snapshot(file, actor.client))
    audit(db, actor, action, file)
    db.flush()
    old = select(Version.id).where(Version.file_id == file.id, Version.name.is_(None)) \
        .order_by(Version.revision.desc()).offset(settings.auto_versions_kept)
    db.execute(delete(Version).where(Version.id.in_(old)).execution_options(synchronize_session=False))
    db.commit()
    return file


def _check_revision(file: File, revision: int):
    if file.revision != revision:
        raise AppError(f"A revisão {revision} é antiga. A revisão atual é {file.revision}. "
                       "Leia o arquivo de novo com read_file e refaça a alteração.", 409)


def _check_quota(db, actor: Actor) -> User:
    user = db.scalar(select(User).where(User.id == actor.user_id).with_for_update())
    if not user:
        raise NotFound("Conta não encontrada.")
    count = db.scalar(select(func.count()).select_from(File).where(File.user_id == actor.user_id))
    if count >= settings.max_files_per_user:
        raise AppError(f"Você chegou ao limite de {settings.max_files_per_user} arquivos (a lixeira conta).")
    return user


def create(db, actor: Actor, name: str, template="proposta") -> File:
    name = clean_name(name)
    if template not in TEMPLATES:
        raise AppError("Template inválido. Opções: " + ", ".join(TEMPLATES))
    user = _check_quota(db, actor)
    folder = Path(settings.templates_dir) / template
    data = json.loads((folder / "dados.json").read_text(encoding="utf-8"))
    today = datetime.now(timezone(timedelta(hours=-3))).date()  # horário de Brasília
    data |= {"numero": f"{user.next_number:03d}/{today.year}", "data": today.isoformat()}
    user.next_number += 1
    file = File(user_id=actor.user_id, name=name, template=template, source="", data={}, assets={}, revision=0)
    db.add(file)
    db.flush()
    assets = {}
    for path in sorted((folder / "imagens").glob("*.png")):  # logo da empresa
        content = path.read_bytes()
        blob = Blob(file_id=file.id, mime="image/png", size=len(content), content=content)
        db.add(blob)
        db.flush()
        assets[path.name] = str(blob.id)
    return _apply(db, actor, file, "create", assets=assets, source=(folder / "main.typ").read_text(encoding="utf-8"),
                  data=document.validate(data))


def rename(db, actor: Actor, file_id, name: str) -> File:
    file = get(db, actor, file_id, lock=True)
    file.name, file.updated_at = clean_name(name), now()
    audit(db, actor, "rename", file)
    db.commit()
    return file


def duplicate(db, actor: Actor, file_id) -> File:
    _check_quota(db, actor)
    src = get(db, actor, file_id)
    file = File(user_id=actor.user_id, name=f"Cópia de {src.name}"[:120], template=src.template,
                source=src.source, data=src.data, assets={}, revision=0)
    db.add(file)
    db.flush()
    assets = {}
    for name, blob_id in src.assets.items():
        old = db.get(Blob, uuid.UUID(blob_id))
        new = Blob(file_id=file.id, mime=old.mime, size=old.size, content=old.content)
        db.add(new)
        db.flush()
        assets[name] = str(new.id)
    return _apply(db, actor, file, "duplicate", assets=assets)


def trash(db, actor: Actor, file_id):
    file = get(db, actor, file_id, lock=True)
    file.deleted_at = now()
    audit(db, actor, "trash", file)
    db.commit()


def untrash(db, actor: Actor, file_id):
    file = get(db, actor, file_id, lock=True, trashed=True)
    file.deleted_at = None
    audit(db, actor, "untrash", file)
    db.commit()


def purge(db, actor: Actor, file_id):
    file = get(db, actor, file_id, lock=True, trashed=True)
    audit(db, actor, "purge", file)
    db.delete(file)
    db.commit()


def purge_expired(db):
    db.execute(delete(File).where(File.deleted_at < now() - timedelta(days=settings.trash_days)))
    db.commit()


# ---------- Edição ----------
def edit_source(db, actor: Actor, file_id, revision: int, edits: list[tuple[str, str]]) -> File:
    file = get(db, actor, file_id, lock=True)
    _check_revision(file, revision)
    source = file.source
    for n, (old, new) in enumerate(edits, 1):
        count = source.count(old) if old else 0
        if count != 1:
            raise AppError(f"Edição {n}: o trecho deve aparecer 1 vez no código, mas aparece {count}. "
                           "Copie o trecho exato, com mais contexto. Nada foi salvo.")
        source = source.replace(old, new)
    return _apply(db, actor, file, "edit_file", source=source)


def update_data(db, actor: Actor, file_id, revision: int, changes: dict) -> File:
    file = get(db, actor, file_id, lock=True)
    _check_revision(file, revision)
    return _apply(db, actor, file, "update_data", data=document.validate(document.merge(file.data, changes)))


# ---------- Imagens ----------
def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:50].strip("-") or "arquivo"


def add_asset(db, actor: Actor, file_id, filename: str, content: bytes) -> str:
    if len(content) > settings.max_image_bytes:
        raise AppError("A imagem passa do limite de 5 MB.", 413)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            with Image.open(io.BytesIO(content), formats=list(IMAGE_FORMATS)) as img:
                fmt, size = img.format, img.width * img.height
                img.verify()
    except Exception:
        raise AppError("Envie uma imagem PNG, JPEG, WebP ou GIF válida.")
    if size > 40_000_000:
        raise AppError("A imagem passa do limite de 40 megapixels.")
    file = get(db, actor, file_id, lock=True)
    if len(file.assets) >= settings.max_images_per_file:
        raise AppError(f"O arquivo já tem {settings.max_images_per_file} imagens.")
    ext, mime = IMAGE_FORMATS[fmt]
    # Remove blobs que nenhum estado usa mais.
    used = set(file.assets.values())
    for assets in db.scalars(select(Version.assets).where(Version.file_id == file.id)):
        used |= set(assets.values())
    db.execute(delete(Blob).where(Blob.file_id == file.id, Blob.id.not_in([uuid.UUID(u) for u in used]))
               .execution_options(synchronize_session=False))
    total = db.scalar(select(func.coalesce(func.sum(Blob.size), 0)).where(Blob.file_id == file.id))
    if total + len(content) > settings.max_blob_bytes_per_file:
        raise AppError("As imagens do arquivo e das suas versões passam de 50 MB.")
    base, n = slug(Path(filename).stem), 2
    name = f"{base}.{ext}"
    while name in file.assets:
        name, n = f"{base}-{n}.{ext}", n + 1
    blob = Blob(file_id=file.id, mime=mime, size=len(content), content=content)
    db.add(blob)
    db.flush()
    _apply(db, actor, file, "add_asset", assets={**file.assets, name: str(blob.id)})
    return name


def remove_asset(db, actor: Actor, file_id, name: str):
    file = get(db, actor, file_id, lock=True)
    if name not in file.assets:
        raise NotFound("Imagem não encontrada.")
    try:
        _apply(db, actor, file, "remove_asset", assets={k: v for k, v in file.assets.items() if k != name})
    except AppError as e:
        if e.status == 422:
            raise AppError("O documento usa esta imagem. Peça ao seu cliente de IA para tirá-la antes.", 409)
        raise


def list_assets(db, file: File) -> list[dict]:
    rows = {str(b.id): b for b in db.scalars(select(Blob).where(Blob.file_id == file.id))}
    return [{"name": n, "path": f"imagens/{n}", "mime": rows[i].mime, "bytes": rows[i].size}
            for n, i in sorted(file.assets.items())]


def asset_content(db, actor: Actor, file_id, name: str) -> tuple[str, bytes]:
    file = get(db, actor, file_id)
    if name not in file.assets:
        raise NotFound("Imagem não encontrada. Veja os nomes com list_assets.")
    blob = db.get(Blob, uuid.UUID(file.assets[name]))
    return blob.mime, blob.content


# ---------- Versões ----------
def save_version(db, actor: Actor, file_id, name: str) -> Version:
    file = get(db, actor, file_id, lock=True)
    name = clean_name(name, "nome da versão")
    count = db.scalar(select(func.count()).select_from(Version)
                      .where(Version.file_id == file.id, Version.name.isnot(None)))
    if count >= 200:
        raise AppError("O arquivo chegou ao limite de 200 versões com nome.")
    version = _snapshot(file, actor.client, name)
    db.add(version)
    audit(db, actor, "save_version", file)
    db.commit()
    return version


def list_versions(db, actor: Actor, file_id) -> list[Version]:
    file = get(db, actor, file_id)
    return list(db.scalars(select(Version).where(Version.file_id == file.id)
                           .order_by(Version.revision.desc(), Version.created_at.desc())))


def restore_version(db, actor: Actor, file_id, version_id) -> File:
    file = get(db, actor, file_id, lock=True)
    version = db.get(Version, _uuid(version_id, "Versão não encontrada."))
    if not version or version.file_id != file.id:
        raise NotFound("Versão não encontrada.")
    return _apply(db, actor, file, "restore_version", source=version.source, data=version.data, assets=version.assets)


# ---------- Saída ----------
def render_of(db, file: File) -> Render:
    return db.get(Render, file.id)


def source_zip(db, file: File) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("main.typ", file.source)
        z.writestr("dados.json", json.dumps(file.data, ensure_ascii=False, indent=2))
        for name, content in _contents(db, file.id, file.assets).items():
            z.writestr(f"imagens/{name}", content)
    return out.getvalue()


def export_account(db, user: User) -> bytes:
    """Todos os dados da conta (LGPD, portabilidade)."""
    actor = Actor(user.id)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("conta.json", json.dumps({"email": user.email, "criada_em": user.created_at.isoformat()}))
        log = db.scalars(select(Audit).where(Audit.user_id == user.id).order_by(Audit.id))
        z.writestr("registro.json", json.dumps([{
            "data": a.at.isoformat(), "cliente": a.client, "acao": a.action,
            "arquivo": str(a.file_id), "revisao": a.revision} for a in log], ensure_ascii=False, indent=1))
        for f in list_files(db, actor) + list_files(db, actor, trashed=True):
            base = f"arquivos/{slug(f.name)}-{str(f.id)[:8]}"
            z.writestr(base + ".zip", source_zip(db, f))
            z.writestr(base + ".pdf", render_of(db, f).pdf)
    return out.getvalue()
