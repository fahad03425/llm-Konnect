"""Fetch and extract one public web page for the local knowledge base."""
from html.parser import HTMLParser
import http.client
from ipaddress import ip_address
import re
import socket
import ssl
from urllib.parse import urlsplit, urlunsplit

from app.core.offline_policy import require_network_feature


MAX_BYTES = 1024 * 1024


def normalize_url(value):
    if len(value) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        raise ValueError("Enter a valid public website URL.")
    url = urlsplit(value)
    expected_port = {"http": 80, "https": 443}.get(url.scheme)
    if not expected_port or not url.hostname or url.username or url.password or url.port not in (None, expected_port):
        raise ValueError("Use a public HTTP or HTTPS URL without credentials or a custom port.")
    host = url.hostname.encode("idna").decode("ascii")
    netloc = f"[{host}]" if ":" in host else host
    return urlunsplit((url.scheme, netloc, url.path or "/", url.query, ""))


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.in_title = False
        self.title = []
        self.body = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "nav", "footer"}:
            self.hidden += 1
        if tag == "title":
            self.in_title = True
        elif tag in {"p", "br", "li", "h1", "h2", "h3", "article", "main", "div"} and not self.hidden:
            self.body.append("\n")

    def handle_endtag(self, tag):
        if self.hidden and tag in {"script", "style", "noscript", "nav", "footer"}:
            self.hidden -= 1
        if tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.hidden:
            self.body.append(data)


def fetch_page(url):
    require_network_feature("Website fetches")
    url = urlsplit(normalize_url(url))
    port = 443 if url.scheme == "https" else 80
    addresses = socket.getaddrinfo(url.hostname, port, type=socket.SOCK_STREAM)
    resolved = [ip_address(addr[4][0]) for addr in addresses]
    if not resolved or any(not ip.is_global or ip.is_multicast for ip in resolved):
        raise ValueError("Website must resolve exclusively to public addresses.")
    # Connect to the validated numeric address while retaining TLS hostname verification.
    address = addresses[0][4]
    family = addresses[0][0]

    class PublicConnection(http.client.HTTPConnection):
        def connect(self):
            sock = socket.socket(family, socket.SOCK_STREAM)
            try:
                sock.settimeout(self.timeout)
                sock.connect(address)
                self.sock = (ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
                             if url.scheme == "https" else sock)
            except BaseException:
                sock.close()
                raise

    conn = PublicConnection(url.hostname, port, timeout=10)
    try:
        conn.request("GET", urlunsplit(("", "", url.path, url.query, "")),
                     headers={"User-Agent": "LLM-Konnect/1.0", "Accept": "text/html,text/plain"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Website returned HTTP {response.status}. Use the final public URL.")
        content_type = response.headers.get_content_type()
        if content_type not in {"text/html", "text/plain"}:
            raise ValueError("Only HTML and plain-text pages are supported.")
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Website response exceeded the 1 MiB limit.")
        text = data.decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    finally:
        conn.close()
    return extract_page(text, content_type, url.hostname)


def extract_page(text, content_type, hostname):
    parser = PageText()
    if content_type == "text/html":
        parser.feed(text)
        text = "".join(parser.body)
    paragraphs = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    if not paragraphs:
        raise ValueError("No usable text was extracted from the website.")
    return " ".join("".join(parser.title).split())[:200] or url.hostname, paragraphs

