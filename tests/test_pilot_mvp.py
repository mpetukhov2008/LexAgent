import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent import AgentError
from app.config import Settings
from app.db import Store
from app.library import ActImport, Library
from app.main import create_app
from app.pilot_eval import evaluate_pilot, rank_metrics, validate_pilot
from app.search_agent import weighted_text_scores
from app.sources import ParserClient, source_act
from scripts.build_case_corpus import prioritize

ROOT = Path(__file__).resolve().parents[1]


def pilot():
    data = ROOT / "eval/pilot"
    return (json.loads((data / "reviewed_cases_v2.json").read_text(encoding="utf-8")),
            json.loads((data / "ai_tasks_v2.json").read_text(encoding="utf-8")))


def test_pilot_has_explicit_labels_and_disjoint_source_groups():
    manifest, annotations = pilot()
    validate_pilot(manifest, annotations)
    assert len(manifest["cases"]) == 10
    assert len(annotations["tasks"]) == 30
    assert sum(t["split"] == "challenge" for t in annotations["tasks"]) == 15
    assert sum(len(t["labels"]) for t in annotations["tasks"]) == 300
    first = annotations["tasks"][0]["labels"]
    assert [first[n] for n in ("А27-2054/2022", "А41-5070/2023",
                               "А13-6744/2024", "А40-124487/2024")] == [2, 1, 1, 1]
    result = evaluate_pilot(manifest, annotations)
    assert result["reference_mode"] == "source_linked_summaries_only"
    assert result["independent_blind_test"] is False
    assert result["splits"]["dev"]["tasks"] == result["splits"]["challenge"]["tasks"] == 15


def test_pilot_rejects_missing_judgment_leakage_and_missing_text():
    manifest, annotations = pilot()
    invalid = copy.deepcopy(annotations)
    invalid["tasks"][0]["labels"].pop("А27-2054/2022")
    with pytest.raises(ValueError, match="explicit"):
        validate_pilot(manifest, invalid)
    invalid = copy.deepcopy(annotations)
    invalid["tasks"][0]["split"] = "challenge"
    with pytest.raises(ValueError, match="leakage"):
        validate_pilot(manifest, invalid)
    with pytest.raises(ValueError, match="Not all pilot"):
        evaluate_pilot(manifest, annotations, acts=[])


def test_strict_metrics_distinguish_thematic_from_close_and_reward_order():
    labels = {"a": 2, "b": 1, "c": 0}
    assert rank_metrics(["a", "b"], labels)["precision_at_5"] == 0.2
    assert rank_metrics(["b"], labels)["recall_at_20"] == 0
    assert rank_metrics(["a", "b"], labels)["ndcg_at_10"] > rank_metrics(
        ["b", "a"], labels)["ndcg_at_10"]


def test_weighted_search_rare_matches_and_exact_case_number(tmp_path):
    scores = weighted_text_scores(
        ["фотографии", "фотографии " * 50, "лицензия"], "фотографии лицензия")
    assert scores[2] > scores[0] == scores[1]
    library = Library(Store(tmp_path / "db"))
    case_id = library.import_act(ActImport(number="А27-2054/2022", court="Учебный суд",
        url="https://kad.arbitr.ru/Card/example", text="Тест без номера в тексте. " * 5))
    assert [a["id"] for a in library.search("A27-2054/2022")] == [case_id]
    assert not library.search("А27-2055/2022")


def test_pilot_prioritizes_reviewed_act_metadata():
    rows = [{"date": "2026-03-01", "instance": "first", "kind": "Определение"},
            {"date": "2025-03-20", "instance": "appeal", "kind": "Постановление"}]
    assert prioritize(rows, {"date": "2025-03-20", "instance": "appeal"})[0] == rows[1]


def test_remote_search_no_model_and_one_page_limit(tmp_path, monkeypatch):
    queries = []

    async def search(self, params, max_pages=None):
        queries.append((params, max_pages))
        acts = [source_act("А27-2054/2022", f"https://kad.arbitr.ru/{n}.pdf")
                for n in range(25)]
        return acts, {"pagination_complete": False, "fetched_pages": 1}

    monkeypatch.setattr(ParserClient, "search_pages", search)
    settings = Settings(database=tmp_path / "db", worker_enabled=False,
                        parser_api_key="test-key")
    with TestClient(create_app(settings)) as client:
        r = client.post("/api/library/remote-search", json={"query": "фотографии Wildberries"})
        assert r.status_code == 200
        assert r.json()["limited"] and len(r.json()["acts"]) == 20
        assert r.json()["received"] == 25
        assert queries == [({"text": "фотографии Wildberries"}, 1)]
        assert "test-key" not in r.text
        assert client.post("/api/library/remote-search", json={"query": "  "}).status_code == 422
        assert client.post("/api/library/remote-search", json={"query": "valid"},
                           headers={"Origin": "https://example.com"}).status_code == 403
        assert client.get("/api/library/remote-search").status_code == 405

        async def fail(self, params, max_pages=None):
            raise AgentError("Источник недоступен")

        monkeypatch.setattr(ParserClient, "search_pages", fail)
        assert client.post("/api/library/remote-search", json={"query": "valid"}).status_code == 422
