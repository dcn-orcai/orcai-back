"""Compilador Typst. Roda em um container sem rede e atende por socket Unix."""
import base64
import json
import os
import re
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

SOCKET = os.environ.get("COMPILER_SOCKET", "/run/orcai/compiler.sock")
TIMEOUT = float(os.environ.get("COMPILE_TIMEOUT", "10"))
MEMORY_KB = int(os.environ.get("COMPILE_MEMORY_MB", "512")) * 1024
MAX_PAGES = 30
MAX_BODY = 90 * 1024 * 1024
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,60}\.(png|jpg|webp|gif)$")
SLOTS = threading.BoundedSemaphore(int(os.environ.get("COMPILE_SLOTS", "3")))
DIAGNOSTIC = re.compile(r"^(?:(?P<file>[^\s:][^:]*):(?P<line>\d+):(?P<col>\d+): )?(?P<kind>error|warning): (?P<msg>.*)$")


def fail(message):
    return {"ok": False, "errors": [{"file": None, "line": None, "column": None, "message": message}]}


def parse(stderr):
    errors = []
    for line in stderr.splitlines():
        m = DIAGNOSTIC.match(line)
        if m and m["kind"] == "error":
            errors.append({"file": m["file"], "line": int(m["line"]) if m["line"] else None,
                           "column": int(m["col"]) if m["col"] else None, "message": m["msg"]})
    return errors or [{"file": None, "line": None, "column": None,
                       "message": "A compilação parou. Causa provável: o limite de memória ou de CPU foi atingido."}]


def typst(work, out, extra, deadline):
    cmd = ["typst", "compile", "--root", ".", "--ignore-system-fonts", "--font-path", "/usr/share/fonts",
           "--package-path", "/opt/packages", "--package-cache-path", "/nonexistent",
           "--diagnostic-format", "short", "--jobs", "1", *extra, "main.typ", out]
    cpu = max(1, int(TIMEOUT) + 1)
    # ulimit: memória (KB), CPU (s) e tamanho de arquivo (blocos de 512 B = 60 MB).
    shell = f'ulimit -v {MEMORY_KB}; ulimit -t {cpu}; ulimit -f 122880; ulimit -c 0; exec "$@"'
    return subprocess.run(["sh", "-c", shell, "sh", *cmd], cwd=work, capture_output=True, text=True, errors="replace",
                          stdin=subprocess.DEVNULL, timeout=max(0.1, deadline - time.monotonic()),
                          env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent"})


def compile_document(req):
    for name in req["assets"]:
        if not NAME.match(name):
            return fail(f"Nome de imagem inválido: {name}")
    work = Path(tempfile.mkdtemp(prefix="c-"))
    out = Path(tempfile.mkdtemp(prefix="o-"))  # fora da raiz: o documento não lê a própria saída
    try:
        (work / "main.typ").write_text(req["source"], encoding="utf-8")
        (work / "dados.json").write_text(json.dumps(req["data"], ensure_ascii=False), encoding="utf-8")
        (work / "imagens").mkdir()
        for name, content in req["assets"].items():
            (work / "imagens" / name).write_bytes(base64.b64decode(content))
        deadline = time.monotonic() + TIMEOUT
        r = typst(work, str(out / "p{p}.png"), ["--format", "png", "--ppi", "120", "--pages", f"1-{MAX_PAGES + 1}"], deadline)
        if r.returncode:
            return {"ok": False, "errors": parse(r.stderr)}
        pages = sorted(out.glob("p*.png"), key=lambda p: int(p.stem[1:]))
        if len(pages) > MAX_PAGES:
            return fail(f"O documento passa do limite de {MAX_PAGES} páginas.")
        r = typst(work, str(out / "out.pdf"), ["--format", "pdf"], deadline)
        if r.returncode:
            return {"ok": False, "errors": parse(r.stderr)}
        b64 = lambda p: base64.b64encode(p.read_bytes()).decode()
        return {"ok": True, "pdf": b64(out / "out.pdf"), "pages": [b64(p) for p in pages]}
    except subprocess.TimeoutExpired:
        return fail(f"A compilação passou do limite de {TIMEOUT:.0f} s.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    def address_string(self):
        return "unix"

    def reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.reply(200, {"ok": True})

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        if size > MAX_BODY:
            return self.reply(413, fail("Conteúdo grande demais."))
        req = json.loads(self.rfile.read(size))
        with SLOTS:
            self.reply(200, compile_document(req))


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    Path(SOCKET).unlink(missing_ok=True)
    with Server(SOCKET, Handler) as server:
        os.chmod(SOCKET, 0o600)
        print(f"compilador em {SOCKET}")
        server.serve_forever()
