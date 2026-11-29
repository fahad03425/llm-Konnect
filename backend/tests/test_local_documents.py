import pytest
from zipfile import ZipFile

from app.ingestion.documents import extract_document


def test_txt_paragraphs_and_cp1252(tmp_path):
    path = tmp_path / "guide.txt"
    path.write_bytes("The caf\xe9 closes at noon.\n\nThe warehouse opens at six.".encode("cp1252"))
    kind, parts = extract_document(path)
    assert kind == "txt"
    assert parts[0][0] == "The caf\xe9 closes at noon."
    assert parts[1][1]["source_section"] == 2


def test_delimited_txt_preserves_connector(tmp_path):
    path = tmp_path / "grid.txt"
    path.write_text("product,quantity\nMug,7\n", encoding="utf8")
    assert extract_document(path) is None


@pytest.mark.parametrize("suffix,content,message", [
    (".txt", b"   ", "no extractable"),
    (".pdf", b"broken", "Malformed PDF"),
    (".docx", b"broken", "Malformed"),
])
def test_invalid_document(tmp_path, suffix, content, message):
    path = tmp_path / ("broken" + suffix)
    path.write_bytes(content)
    with pytest.raises(ValueError, match=message):
        extract_document(path)


def test_pdf_physical_page_and_blank_page(tmp_path):
    import pymupdf

    path = tmp_path / "rules.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((40, 40), "The order code is PEARL.")
        pdf.save(path)
    assert extract_document(path)[1] == [("The order code is PEARL.", {"source_page": 2})]


def test_scanned_pdf_has_clear_error(tmp_path):
    import pymupdf

    path = tmp_path / "scan.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        raster = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 16), False)
        raster.clear_with(255)
        page.insert_image(pymupdf.Rect(40, 40, 60, 60), pixmap=raster)
        pdf.save(path)
    with pytest.raises(ValueError, match="require OCR"):
        extract_document(path)


def test_docx_preserves_paragraph_and_table(tmp_path):
    path = tmp_path / "memo.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", """
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:p><w:r><w:t>Record summary</w:t></w:r></w:p>
          <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Country</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>Kenya</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body>
        </w:document>""")
    assert extract_document(path)[1] == [
        ("Record summary", {"source_section": 1, "section_kind": "Paragraph"}),
        ("Country | Kenya", {"source_section": 2, "section_kind": "Table"}),
    ]

def test_legacy_xls_uses_local_reader(tmp_path):
    from app.connectors.csv_excel import ExcelConnector
    import struct
    def biff(code,data):
     return struct.pack('<HH',code,len(data))+data
    def label(row,col,text):
     return biff(4,struct.pack('<HH',row,col)+b'\x00'*3+bytes([len(text)])+text)
    legacy=biff(9,struct.pack('<HH',2,16))
    legacy+=b''.join(label(0,i,name) for i,name in enumerate((b'product_id',b'quantity',b'invoice_id')))
    legacy+=label(1,0,b'Example Medicine Lotion')+biff(2,struct.pack('<HH',1,1)+b'\x00'*3+struct.pack('<H',23))+label(1,2,b'INV-7004')+biff(10,b'')
    path = tmp_path / "legacy.xls"
    path.write_bytes(legacy)
    frame = ExcelConnector(str(path)).fetch()
    assert frame.iloc[0]["quantity"] == 23
    assert frame.iloc[0]["source_row"] == 2


def test_xlsx_preserves_selected_sheet_rows_and_date(tmp_path):
    from datetime import datetime
    from openpyxl import Workbook
    from app.connectors.csv_excel import ExcelConnector

    path = tmp_path / "sample.xlsx"
    book = Workbook()
    book.active.title = "North"
    book.active.append(["product_id", "quantity", "date"])
    book.active.append(["Mug", 7, datetime(2026, 1, 5)])
    sheet = book.create_sheet("South")
    sheet.append(["product_id", "quantity", "date"])
    sheet.append(["Tray", 4, datetime(2026, 2, 7)])
    sheet.append(["Rack", None, datetime(2026, 2, 8)])
    book.save(path)
    reader = ExcelConnector(str(path))
    assert reader.list_sheets() == ["North", "South"]
    frame = reader.fetch(sheet_name="South")
    assert frame.attrs["selected_sheet"] == "South"
    assert frame.source_row.tolist() == [2, 3]
    assert str(frame.iloc[0]["date"]).startswith("2026-02-07")
    assert frame.quantity.isna().sum() == 1
    with pytest.raises(ValueError, match="does not exist"):
        reader.fetch(sheet_name="Missing")


@pytest.mark.parametrize("extension,location", [
    ("txt", {"source_section": 1}),
    ("pdf", {"source_page": 2}),
    ("docx", {"source_section": 1}),
    ("csv", {"source_row": 2}),
    ("xlsx", {"source_row": 2, "source_sheet": "Stock"}),
    ("xls", {"source_row": 2, "source_sheet": "Sheet 1"}),
])
def test_ingest_and_serialize_citation(extension, location, tmp_path, monkeypatch):
    import struct
    from types import SimpleNamespace

    import numpy as np
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import kb
    from app.core.config import settings
    from app.ingestion.store import KnowledgeBase
    from app.rag.chat import RAGChat
    from app.rag.models import ChatResponse

    path = tmp_path / f"source.{extension}"
    headers = ("product_id", "quantity", "invoice_id")
    row = ("Test Medicine Tablet", 7, "INV-101")
    mapping = dict(zip(headers, headers)) if extension in {"csv", "xlsx", "xls"} else None
    if extension == "txt":
        path.write_text("The warehouse label is Sample Harbor.", encoding="utf-8")
    elif extension == "pdf":
        import pymupdf
        with pymupdf.open() as pdf:
            pdf.new_page()
            pdf.new_page().insert_text((40, 40), "The warehouse label is Sample Harbor.")
            pdf.save(path)
    elif extension == "docx":
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Sample Harbor</w:t></w:r></w:p></w:body></w:document>')
    elif extension == "csv":
        path.write_text("product_id,quantity,invoice_id\nTest Medicine Tablet,7,INV-101\n",
                        encoding="utf-8")
    elif extension == "xlsx":
        from openpyxl import Workbook
        book = Workbook()
        book.active.title = "Stock"
        book.active.append(headers)
        book.active.append(row)
        book.save(path)
    else:
        def biff(code, data):
            return struct.pack("<HH", code, len(data)) + data

        def label(index, col, value):
            value = value.encode("ascii")
            return biff(4, struct.pack("<HH", index, col) + bytes(3) + bytes([len(value)]) + value)

        path.write_bytes(biff(9, struct.pack("<HH", 2, 16))
                         + b"".join(label(0, i, name) for i, name in enumerate(headers))
                         + label(1, 0, row[0])
                         + biff(2, struct.pack("<HH", 1, 1) + bytes(3) + struct.pack("<H", row[1]))
                         + label(1, 2, row[2]) + biff(10, b""))

    monkeypatch.setattr(settings, "chroma_process_isolation", False)
    store = KnowledgeBase(chroma_dir=str(tmp_path / "vectors"))
    embedder = SimpleNamespace(encode=lambda texts, **kw: np.tile([1., 0., 0.], (len(texts), 1)))
    monkeypatch.setattr(store, "_get_embedder", lambda *args, **kwargs: embedder)
    monkeypatch.setattr(kb, "_kb", store)
    domain = "ecommerce" if extension == "txt" else "pharmacy"
    app = FastAPI()
    app.include_router(kb.router)
    with TestClient(app) as client:
        result = client.post("/api/kb/ingest", json={
            "file_path": str(path), "domain": domain, "mapping": mapping,
            "sheet_name": location.get("source_sheet"),
        })
        assert result.status_code == 200, result.text
        file_id = result.json()["file_id"]
        response = client.post("/api/kb/search", json={
            "query": "Sample Harbor" if mapping is None else "INV-101",
            "domain": domain, "file_ids": [file_id],
        })
        assert response.status_code == 200, response.text

    hits = response.json()
    assert len(hits) == 1
    from app.ingestion.models import RetrievedChunk
    chunk = RetrievedChunk.model_validate(hits[0])
    assert store._get_chroma(domain).count() == 1
    if domain == "ecommerce":
        assert store._get_chroma("pharmacy").count() == 0
        assert all(not item.name.startswith("stage_") for item in store._chroma_client.list_collections())
    refs = RAGChat._format_sources(None, [chunk])
    sources = ChatResponse(answer="fixture", route="rag", sources=refs, session_id="test",
                           timing=0).model_dump()["sources"]
    assert sources[0]["source_file"] == path.name
    assert sources[0]["file_id"] == file_id
    assert sources[0]["chunk_id"] == chunk.metadata["chunk_id"]
    for field, expected in location.items():
        assert sources[0][field] == expected


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("quote,has_evidence", [("The label is Pine Harbor.", True), ("Invented label", False)])
def test_strict_offline_ask_verifies_selected_document_quote(monkeypatch, stream, quote, has_evidence):
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.core.config import settings
    from app.ingestion.models import RetrievedChunk
    from app.ingestion.registry import file_registry
    from app.rag import chat
    from app.rag.models import ChatRequest

    monkeypatch.setattr(settings, "strict_offline", True)
    monkeypatch.setattr(file_registry, "get_file_by_id", lambda _: SimpleNamespace(
        file_id="chosen", domain="pharmacy", status="active", strategy="document",
    ))
    monkeypatch.setattr(chat, "session_manager", Mock())
    query = chat.RAGChat()
    search = Mock(return_value=[RetrievedChunk(
        text="The label is Pine Harbor.", score=0.9,
        metadata={"source_file": "guide.pdf", "source_page": 2, "file_id": "chosen"},
    )])
    monkeypatch.setattr(query.kb, "search", search)
    monkeypatch.setattr(query, "_resolve_request_chat_model", lambda *_: "local-test")
    inference = Mock(side_effect=[json.dumps({"quote": quote}), json.dumps({"answer": "Pine Harbor", "supported": True})])
    monkeypatch.setattr(chat.llm, "chat", inference)

    request = ChatRequest(question="What is the label?", session_id="document-test",
                          domain="pharmacy", file_ids=["chosen"])
    if stream:
        payload = json.loads(next(query.ask_stream(request)))
        answer = payload["chunk"]
    else:
        payload = query.ask(request).model_dump()
        answer = payload["answer"]
    search.assert_called_once_with(query=request.question, domain="pharmacy", file_ids=["chosen"])
    assert inference.call_count == (2 if has_evidence else 1)
    if has_evidence:
        assert answer == quote
        assert [(ref["source_file"], ref["source_page"]) for ref in payload["sources"]] == [("guide.pdf", 2)]
    else:
        assert "No supported answer" in answer
        assert payload["sources"] == []
