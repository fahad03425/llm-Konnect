"""Application boundary checks for the opt-in strict offline runtime."""
from ipaddress import ip_address
from urllib.parse import urlsplit

from app.core.config import settings


class OfflinePolicyError(ValueError):
    """An operation is unavailable under the current offline policy."""


def strict_offline():
    return settings.strict_offline


def require_network_feature(feature):
    if strict_offline():
        raise OfflinePolicyError(f"{feature} is unavailable in strict offline mode.")


def require_ollama_endpoint(endpoint):
    if not strict_offline():
        return
    url = None
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        local = ip_address(host).is_loopback if host.casefold() != "localhost" else True
    except ValueError:
        local = False
    if not local or url is None or url.scheme not in {"http", "https"} or url.username or url.password:
        raise OfflinePolicyError("Strict offline mode requires a loopback Ollama HTTP endpoint.")


def open_ollama_request(request, *, timeout):
    from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener, urlopen

    if not strict_offline():
        return urlopen(request, timeout=timeout)
    require_ollama_endpoint(request.full_url)

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    return build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout)


def install_socket_guard():
    """Reject external Python socket connections in a strict-offline server."""
    import sys

    if not strict_offline():
        return
    def check(event, args):
        if event in {"socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr", "socket.getaddrinfo"}:
            host = args[0]
        elif event in {"socket.connect", "socket.sendto"}:
            address = args[1]
            if not isinstance(address, tuple):
                return  # Local IPC.
            host = address[0]
        else:
            return
        if host is None or str(host).casefold() == "localhost":
            return
        try:
            if ip_address(host).is_loopback:
                return
        except ValueError:
            pass
        raise OfflinePolicyError("External network access is blocked in strict offline mode.")
    sys.addaudithook(check)
