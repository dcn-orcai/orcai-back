import base64

import httpx

from .config import settings
from .errors import AppError, CompileError


def compile_document(source: str, data: dict, assets: dict[str, bytes]) -> tuple[bytes, list[bytes]]:
    body = {"source": source, "data": data, "assets": {n: base64.b64encode(c).decode() for n, c in assets.items()}}
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=settings.compiler_socket), timeout=45) as client:
            result = client.post("http://compiler/", json=body).json()
    except (httpx.HTTPError, ValueError):
        raise AppError("O compilador está indisponível. Tente de novo em instantes.", 503)
    if not result["ok"]:
        raise CompileError(result["errors"])
    return base64.b64decode(result["pdf"]), [base64.b64decode(p) for p in result["pages"]]
