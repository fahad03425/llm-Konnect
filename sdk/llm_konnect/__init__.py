"""Public client for the local LLM-Konnect API."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

__all__ = ["KonnectClient", "KonnectError"]


class KonnectError(RuntimeError):
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class KonnectClient:
    """Use a running loopback backend with explicit domain and source scope."""

    def __init__(self, base_url="http://127.0.0.1:8760", *, domain="pharmacy", timeout=120):
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
                or url.username or url.password or url.path not in ("", "/")
                or url.query or url.fragment):
            raise ValueError("Use a loopback HTTP origin without credentials.")
        _ = url.port
        self.base_url = base_url.rstrip("/")
        self.domain = domain
        self.timeout = timeout
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(self, route, payload=None):
        request = Request(
            self.base_url + route,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            try:
                message = json.load(exc).get("detail", exc.reason)
            except (ValueError, AttributeError):
                message = exc.reason
            finally:
                exc.close()
            raise KonnectError(str(message), status=exc.code) from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise KonnectError("Could not read a response from the local LLM-Konnect backend.") from exc

    def health(self):
        return self._request("/api/health")

    def ingest(self, file_path, *, mapping=None, sheet_name=None):
        """Index a file available to the local backend using its existing connector."""
        return self._request("/api/kb/ingest", {
            "file_path": str(file_path), "domain": self.domain,
            "mapping": mapping, "sheet_name": sheet_name,
        })

    def index_website(self, url, *, refresh=False):
        return self._request("/api/kb/websites", {
            "url": url, "refresh": refresh, "domain": self.domain,
        })

    def ask(self, question, *, session_id, file_ids):
        """Return the answer, route, calculations and source references."""
        if isinstance(file_ids, str) or not file_ids:
            raise ValueError("Select one or more source IDs.")
        return self._request("/api/chat", {
            "question": question, "session_id": session_id,
            "file_ids": list(file_ids), "domain": self.domain,
        })

    def kpis(self, file_path, *, mapping=None, sheet_name=None, filters=None):
        return self._request("/api/analytics/kpis", {
            "file_path": str(file_path), "domain": self.domain, "filters": filters,
            "mapping": mapping, "sheet_name": sheet_name,
        })

    def report(self, file_path, *, mapping=None, sheet_name=None, filters=None,
               range_preset=None, formats=("html", "pdf")):
        return self._request("/api/report/generate", {
            "file_path": str(file_path), "domain": self.domain, "filters": filters,
            "mapping": mapping, "sheet_name": sheet_name,
            "range_preset": range_preset, "formats": list(formats),
        })

