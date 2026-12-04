"""Busca HTTPS sem permitir acesso a redes internas (SSRF)."""
import ipaddress
import socket
import time
from urllib.parse import urljoin, urlsplit

import httpx


class FetchError(Exception):
    pass


def fetch(url: str, max_bytes: int, accept: str, redirects: int = 0, seconds: float = 8) -> bytes:
    started = time.monotonic()
    try:
        for _ in range(redirects + 1):
            u = urlsplit(url)
            if u.scheme != "https" or not u.hostname or u.username or (u.port or 443) != 443:
                raise FetchError
            ips = {info[4][0] for info in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)}
            parsed = [ipaddress.ip_address(ip) for ip in ips]
            if not parsed or any(not ip.is_global or ip.is_multicast for ip in parsed):
                raise FetchError
            ip = sorted(ips, key=lambda i: ":" in i)[0]  # conecta no IP já conferido
            raw = b""
            with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as http:
                with http.stream("GET", httpx.URL(url).copy_with(host=ip),
                                 headers={"Host": u.hostname, "Accept": accept},
                                 extensions={"sni_hostname": u.hostname}) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code != 200:
                        raise FetchError
                    for chunk in response.iter_bytes(65_536):
                        raw += chunk
                        if len(raw) > max_bytes or time.monotonic() - started > seconds:
                            raise FetchError
            return raw
        raise FetchError
    except (OSError, ValueError, httpx.HTTPError, httpx.InvalidURL) as e:
        raise FetchError from e
