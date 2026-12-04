import socket

# No Windows, o Python demora ao tentar IPv6 em "localhost". Os testes usam só IPv4.
_original = socket.getaddrinfo


def only_ipv4(host, port, family=0, *args, **kw):
    local = host in ("localhost", b"localhost")
    return _original(host, port, socket.AF_INET if local else family, *args, **kw)


socket.getaddrinfo = only_ipv4
