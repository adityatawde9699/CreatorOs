"""Guard against server-side request forgery through user-configured provider URLs."""

import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeURLError(ValueError):
    pass


def validate_base_url(url: str, *, allow_private: bool) -> str:
    """Reject URLs that would let a workspace make the server call internal services.

    Checked when a config is saved and again before each call (DNS can change).
    """
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http"):
        raise UnsafeURLError("Provider URL must use https")
    if parts.username or parts.password:
        raise UnsafeURLError("Provider URL must not contain credentials")
    host = parts.hostname
    if not host:
        raise UnsafeURLError("Provider URL has no host")
    if allow_private:
        return url
    if parts.scheme != "https":
        raise UnsafeURLError("Provider URL must use https")
    try:
        infos = socket.getaddrinfo(host, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise UnsafeURLError("Provider host could not be resolved") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURLError("Provider URL points to a private or reserved network address")
    return url
