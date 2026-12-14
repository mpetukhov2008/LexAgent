"""User-owned PDF / image OCR input boundaries and browser-facing contract."""

import asyncio
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.agent import AgentError
from app.config import Settings
from app.main import create_app
from app.upload_processing import decode_upload, validate_upload


def png_bytes(width=3, height=2):
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" +
            struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00" +
            b"\x00\x00\x00\x00")


def test_file_types_and_size_validation():
    assert validate_upload(b"%PDF-1.7\nvalid", "document.pdf") == ".pdf"
    assert validate_upload(png_bytes(), "document.png") == ".png"
    assert validate_upload(b"\xff\xd8\xff\xc0\x00\x07\x08\x00\x03\x00\x04", "x.jpg") == ".jpg"
    for data, name in [(b"bad", "document.pdf"),
                       (b"", "document.pdf"),
                       (b"%PDF" + b"x" * 10_000_000, "document.pdf"),
                       (png_bytes(12000, 12000), "document.png"),
                       (b"<svg/>", "evil.svg"),
                       (b"not-an-image", "scan.jpg")]:
        with pytest.raises(AgentError):
            validate_upload(data, name)


def test_extracted_preview_marks_truncation_and_ocr():
    preview = decode_upload({
        "pages": [{"page": 1, "text": "А" * 13000}],
        "page_quality": [{"origin": "ocr"}],
    })
    assert preview["text"] == ""
    assert preview["selection_required"]
    assert preview["extracted_pages"][0]["text"] == "А" * 13000
    assert preview["extracted_characters"] == 13000
    assert preview["truncated"] and preview["ocr_used"] and preview["review_required"]
    with pytest.raises(AgentError, match="Текст не найден"):
        decode_upload({"pages": [{"page": 1, "text": ""}]})


def test_upload_api_pdf_image_and_boundary(tmp_path, monkeypatch):
    settings = Settings(database=tmp_path / "test.sqlite3",
                        document_dir=tmp_path / "originals", worker_enabled=False)

    async def pdf_text(path, settings):
        assert path.suffix == ".pdf"
        return {"pages": [{"page": 1, "text": "Доказательство: документ ответчика"}],
                "page_quality": [{"origin": "pdf_text"}]}

    async def image_ocr(path, settings):
        assert path.suffix == ".png"
        return {"pages": [{"page": 1, "text": "Распознанный текст скана"}],
                "page_quality": [{"origin": "ocr"}]}

    monkeypatch.setattr("app.pdf_processing.extract_document", pdf_text)
    monkeypatch.setattr("app.main.extract_image", image_ocr)
    with TestClient(create_app(settings)) as client:
        pdf = b"%PDF-1.7\n" + b"0" * 301000
        response = client.post("/api/documents/extract", content=pdf,
                               headers={"X-Document-Name": "document.pdf"})
        assert response.status_code == 200, response.text
        data = response.json()
        assert "Доказательство" in data["text"] and not data["ocr_used"]
        assert client.get(data["original_url"]).content == pdf
        assert client.post("/api/runs", content=b"x" * 300001).status_code == 413

        response = client.post("/api/documents/extract", content=png_bytes(),
                               headers={"X-Document-Name": "document.png"})
        assert response.status_code == 200, response.text
        assert response.json()["ocr_used"] and not response.json().get("original_url")

        assert client.post("/api/documents/extract", content=b"bad",
                           headers={"X-Document-Name": "document.pdf"}).status_code == 422
        assert client.post("/api/documents/extract", content=png_bytes(),
                           headers={"X-Document-Name": "document.png",
                                    "Origin": "https://untrusted.example"}).status_code == 403
        assert client.post("/api/documents/extract", content=b"x" * 10_000_001,
                           headers={"X-Document-Name": "document.pdf"}).status_code == 413


def test_cancelled_image_ocr_reaps_child(tmp_path, monkeypatch):
    from app.upload_processing import extract_image

    process = SimpleNamespace(
        returncode=None, communicate=AsyncMock(side_effect=asyncio.CancelledError),
        kill=lambda: setattr(process, "returncode", -1), wait=AsyncMock(return_value=-1),
    )
    monkeypatch.setattr("app.upload_processing.ocr_ready", lambda *args: True)
    monkeypatch.setattr("app.upload_processing.tesseract_path", lambda *args: "tesseract")
    monkeypatch.setattr(
        "app.upload_processing.asyncio.create_subprocess_exec", AsyncMock(return_value=process)
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(extract_image(tmp_path / "scan.png", Settings()))
    assert process.returncode == -1
    process.wait.assert_awaited_once()


def test_long_document_preserves_late_pages_for_explicit_selection():
    preview = decode_upload({
        "pages": [{"page": 1, "text": "A" * 12000},
                  {"page": 2, "text": "Существенное условие на последней странице"}],
        "page_quality": [{"page": 1, "origin": "pdf_text"},
                         {"page": 2, "origin": "pdf_text"}],
    })
    assert preview["text"] == ""  # A prefix must not be submitted as a full document.
    assert preview["selection_required"]
    assert "последней" in preview["extracted_pages"][1]["text"]


def test_incomplete_extraction_requires_explicit_review_even_for_short_text():
    preview = decode_upload({
        "pages": [{"page": 1, "text": "Текст первой страницы"}, {"page": 2, "text": ""}],
        "page_quality": [{"page": 1, "origin": "pdf_text"},
                         {"page": 2, "origin": "unknown", "status": "ocr_unavailable"}],
    })
    assert preview["text"] == "" and preview["selection_required"]
    assert preview["extraction_incomplete"]


def test_excerpt_scope_is_validated_and_retained():
    from pydantic import ValidationError

    from app.schemas import Document

    source = {"source_kind": "pdf", "page_count": 20, "extracted_characters": 50000,
              "excerpt": True, "original_sha256": "a" * 64}
    with pytest.raises(ValidationError, match="Подтвердите"):
        Document(name="Договор", text="Выбранный текст", origin=source)
    doc = Document(name="Договор", text="Выбранный текст", origin={**source, "reviewed": True})
    assert doc.model_dump()["origin"]["excerpt"]
    assert doc.model_dump()["origin"]["original_sha256"] == "a" * 64


def test_original_upload_digest_can_be_used_after_run_reload(tmp_path, monkeypatch):
    settings = Settings(database=tmp_path / "test.sqlite3",
                        document_dir=tmp_path / "originals", worker_enabled=False)

    async def pdf_text(path, settings):
        return {"pages": [{"page": 1, "text": "A" * 13000}],
                "page_quality": [{"origin": "pdf_text"}]}

    monkeypatch.setattr("app.pdf_processing.extract_document", pdf_text)
    with TestClient(create_app(settings)) as client:
        upload = client.post("/api/documents/extract", content=b"%PDF-1.7\\nexample",
                             headers={"X-Document-Name": "long.pdf"}).json()
        payload = client.get("/api/samples/complete").json()
        payload["documents"] = [{
            "name": "Фрагмент", "text": "Выбранный фрагмент",
            "origin": {"source_kind": "pdf", "page_count": 1,
                       "extracted_characters": 13000, "excerpt": True, "reviewed": True,
                       "original_sha256": upload["original_sha256"]},
        }]
        created = client.post("/api/runs", json=payload,
                              headers={"Idempotency-Key": "excerpt-scope-test"})
        assert created.status_code == 201, created.text
        stored = client.get("/api/runs/" + created.json()["id"]).json()
        origin = stored["payload"]["documents"][0]["origin"]
        assert origin["excerpt"] and origin["reviewed"]
        original = client.get("/api/documents/" + origin["original_sha256"] + "/original")
        assert original.status_code == 200
