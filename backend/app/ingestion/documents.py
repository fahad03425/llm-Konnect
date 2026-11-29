"""Local text extraction with physical source locations."""
import csv
import re
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from app.security.crypto import decrypt_file_to_bytes

_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _word_text(element):
    return "".join(node.text or "" for node in element.iter(_WORD + "t")).strip()


def _docx_parts(data):
    try:
        with ZipFile(BytesIO(data)) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > 16 * 1024 * 1024:
                raise ValueError("DOCX document content exceeds the local extraction limit.")
            xml = archive.read(entry)
        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
            raise ValueError("DOCX XML declarations are unsupported.")
        body = ET.fromstring(xml).find(_WORD + "body")
        if body is None:
            raise ValueError("DOCX contains no document body.")
    except (BadZipFile, KeyError, ET.ParseError, RuntimeError) as exc:
        raise ValueError("Malformed or encrypted DOCX document.") from exc
    for number, block in enumerate(body, 1):
        if block.tag == _WORD + "p":
            yield _word_text(block), {"source_section": number, "section_kind": "Paragraph"}
        elif block.tag == _WORD + "tbl":
            rows = [
                " | ".join(" ".join(_word_text(p) for p in cell.iter(_WORD + "p")) for cell in row.findall(_WORD + "tc"))
                for row in block.findall(_WORD + "tr")
            ]
            yield "\n".join(rows), {"source_section": number, "section_kind": "Table"}


def extract_document(path, *, force_table=False):
    """Return document sections, or None for sources handled by table connectors."""
    suffix = Path(path).suffix.lower()
    if suffix not in {".txt", ".pdf", ".docx"} or "://" in str(path):
        return None
    if suffix == ".txt" and force_table:
        return None
    data = decrypt_file_to_bytes(path)
    if suffix == ".txt":
        text = _decode_text(data)
        if "\x00" in text:
            raise ValueError("TXT contains binary data or an unsupported encoding.")
        lines = [line for line in text.splitlines() if line.strip()]
        if len(lines) >= 2:
            try:
                dialect = csv.Sniffer().sniff("\n".join(lines[:12]), delimiters=",\t;|")
                if dialect.delimiter != " ":
                    return None
            except csv.Error:
                pass
        parts = [(part, {"source_section": i, "section_kind": "Paragraph"})
                 for i, part in enumerate(re.split(r"\n[ \t]*\n+", text), 1)]
    elif suffix == ".pdf":
        import pymupdf as fitz
        try:
            with fitz.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise ValueError("Password-protected PDFs are unsupported.")
                parts = [(page.get_text(), {"source_page": page.number + 1}) for page in doc]
        except (fitz.FileDataError, fitz.EmptyFileError) as exc:
            raise ValueError("Malformed PDF document.") from exc
    else:
        parts = list(_docx_parts(data))
    result = [(text.strip(), location) for text, location in parts if text.strip()]
    if not result:
        if suffix == ".pdf":
            raise ValueError("PDF contains no extractable text. Scanned PDFs require OCR, which this importer does not run.")
        raise ValueError("Document contains no extractable text.")
    return suffix[1:], result
