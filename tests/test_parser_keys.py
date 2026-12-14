"""Separate service credentials, compatibility, partial availability and cache isolation."""

import asyncio
import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent import AgentError
from app.config import Settings
from app.main import create_app
from app.sources import ParserClient, source_act


@pytest.mark.parametrize(
    "legacy,kad,ras,expected",
    [
        ("", "", "", ("", "")),
        ("shared-test", "", "", ("shared-test", "shared-test")),
        ("shared-test", "kad-test", "", ("kad-test", "shared-test")),
        ("shared-test", "", "ras-test", ("shared-test", "ras-test")),
        ("shared-test", " kad-test ", " ras-test ", ("kad-test", "ras-test")),
    ],
)
def test_env_service_keys_and_legacy_fallback(monkeypatch, legacy, kad, ras, expected):
    monkeypatch.setenv("PARSER_API_KEY", legacy)
    monkeypatch.setenv("PARSER_KAD_API_KEY", kad)
    monkeypatch.setenv("PARSER_RAS_API_KEY", ras)
    settings = Settings.from_env()
    assert (settings.kad_api_key, settings.ras_api_key) == expected
    assert all(value not in repr(settings) for value in expected if value)


def test_each_service_uses_its_own_key_for_lookup_search_and_pdf(tmp_path):
    captured = []

    def handler(request):
        captured.append((request.url.path, request.url.params["key"]))
        if request.url.path.endswith("/pdf_download"):
            return httpx.Response(200, json={
                "Success": 1, "pdfContent": base64.b64encode(b"%PDF-test").decode(),
            })
        if request.url.path.endswith("/details_by_number"):
            return httpx.Response(200, json={"Success": 1, "Cases": []})
        return httpx.Response(200, json={"done": 1, "items": [], "pages": 1})

    settings = Settings(parser_kad_api_key="kad-test", parser_ras_api_key="ras-test",
                        parser_api_key="legacy-test")
    client = ParserClient(settings, httpx.MockTransport(handler), tmp_path)

    async def run():
        await client.case_by_number("А70-1/2026")
        await client.search("фотографии")
        for source in ("kad", "ras"):
            act = source_act("А70-1/2026", "https://kad.arbitr.ru/test.pdf", source=source)
            assert await client.download_document(act) == b"%PDF-test"

    asyncio.run(run())
    assert captured == [
        ("/parser/arbitr_api/details_by_number", "kad-test"),
        ("/parser/ras_arbitr_api/search", "ras-test"),
        ("/parser/arbitr_api/pdf_download", "kad-test"),
        ("/parser/ras_arbitr_api/pdf_download", "ras-test"),
    ]


def test_cache_isolation_when_only_one_key_changes(tmp_path):
    captured = []

    def handler(request):
        captured.append((request.url.path, request.url.params["key"]))
        return httpx.Response(200, json={"Success": 1, "Cases": [], "items": [], "pages": 1})

    settings = Settings(parser_kad_api_key="kad-test", parser_ras_api_key="ras-test")
    client = ParserClient(settings, httpx.MockTransport(handler), tmp_path)

    async def run():
        await client.case_by_number("А70-1/2026")
        await client.search("фотографии")
        settings.parser_ras_api_key = "new-ras-test"
        await client.case_by_number("А70-1/2026")
        await client.search("фотографии")
        settings.parser_ras_api_key = ""
        with pytest.raises(AgentError, match="Банк решений"):
            await client.search("фотографии")

    asyncio.run(run())
    assert captured == [
        ("/parser/arbitr_api/details_by_number", "kad-test"),
        ("/parser/ras_arbitr_api/search", "ras-test"),
        ("/parser/ras_arbitr_api/search", "new-ras-test"),
    ]
    assert client.calls == 3


@pytest.mark.parametrize("configured", ["kad", "ras"])
def test_missing_other_key_does_not_consume_quota(tmp_path, configured):
    captured = []

    def handler(request):
        captured.append(request.url.path)
        return httpx.Response(200, json={"Success": 1, "Cases": [], "items": [], "pages": 1})

    settings = Settings(**{f"parser_{configured}_api_key": "test-key"})
    client = ParserClient(settings, httpx.MockTransport(handler), tmp_path)
    result = asyncio.run(client.diagnose())
    other = "ras" if configured == "kad" else "kad"
    assert result[configured]["ok"] and not result[other]["ok"]
    assert client.calls == len(captured) == 1
    assert "test-key" not in str(result)


@pytest.mark.parametrize("kad,ras", [(False, False), (True, False), (False, True), (True, True)])
def test_public_config_exposes_only_per_service_readiness(tmp_path, kad, ras):
    settings = Settings(database=tmp_path / "db", worker_enabled=False,
                        parser_kad_api_key="private-kad-test" if kad else "",
                        parser_ras_api_key="private-ras-test" if ras else "")
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/config")
        data = response.json()
        assert data["parser_configured"] == (kad or ras)
        assert data["parser_kad_configured"] == kad
        assert data["parser_ras_configured"] == ras
        assert "private-" not in response.text
