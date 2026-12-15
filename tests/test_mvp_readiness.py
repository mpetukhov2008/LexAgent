import asyncio
import json

import httpx

from app.agent import IntakeAgent, YandexProvider, conflicts_for
from app.agents.report import ReportAgent
from app.budget import BudgetedProvider
from app.config import Settings
from app.research_service import ResearchService
from tests.test_agent import sample


def model_reply(value):
    return httpx.Response(200, json={"choices": [{
        "message": {"content": json.dumps(value, ensure_ascii=False)},
    }]})


def test_unknown_placement_is_not_a_competing_account():
    facts = [
        {"field": "placement", "value": "Самостоятельно загрузил продавец"},
        {"field": "placement", "value": "Лицо, загрузившее изображения, не установлено"},
    ]
    assert not conflicts_for(facts)
    facts.append({"field": "placement", "value": "Автоматическое размещение площадкой"})
    assert conflicts_for(facts)


def test_structured_intake_keeps_only_exact_quotes():
    payload = sample()
    payload.update(mode="yandex", consent_to_yandex=True)
    valid = {"field": "platform", "value": "Ozon", "source_id": "narrative",
             "quote": payload["narrative"][:16]}
    forged = dict(valid, quote="Неподтверждённая цитата")

    def reply(request):
        body = json.loads(request.content)
        assert body["response_format"]["json_schema"]["name"] == "intake_facts"
        assert "tools" not in body
        return model_reply({"facts": [valid, forged]})

    settings = Settings(api_key="mock-key", folder_id="folder")
    provider = YandexProvider(settings, httpx.MockTransport(reply))
    budget = {}
    wrapped = BudgetedProvider(provider, budget, 3, lambda: None)
    result = asyncio.run(IntakeAgent(payload, settings, provider=wrapped).run(lambda *_: None))
    assert len(result["facts"]) == 1 and len(result["questions"]) == 5
    assert budget["model_calls"] == 1
    assert "Отброшено" in result["limits"][-1]


def test_report_never_uses_blocked_or_invented_citations():
    evidence = [{"id": name, "text_verified": True} for name in ("ok", "blocked")]
    critique = {"issues": [{"blocking": True, "evidence_ids": ["blocked"]}]}

    def reply(request):
        body = json.loads(request.content)
        assert body["response_format"]["json_schema"]["name"] == "grounded_report"
        return model_reply({"conclusions": [
            {"text": "Допустимый предварительный вывод", "evidence_ids": ["ok"]},
            {"text": "Заблокированный предварительный вывод", "evidence_ids": ["blocked"]},
            {"text": "Тезис с выдуманной ссылкой", "evidence_ids": ["unknown"]},
        ]})

    provider = YandexProvider(Settings(api_key="mock-key", folder_id="folder"),
                              httpx.MockTransport(reply))
    result = asyncio.run(ReportAgent(provider).run({}, [], evidence, critique, lambda *_: None))
    assert [item["evidence_ids"] for item in result["conclusions"]] == [["ok"]]
    assert "2" in result["missing_evidence"][0]


def test_global_block_produces_source_memo_without_model_call():
    def forbidden(_):
        raise AssertionError("Blocked report must not spend any model call")

    provider = YandexProvider(Settings(api_key="mock-key", folder_id="folder"),
                              httpx.MockTransport(forbidden))
    result = asyncio.run(ReportAgent(provider).run(
        {}, [], [{"id": "ok", "text_verified": True}],
        {"issues": [{"blocking": True, "evidence_ids": []}]}, lambda *_: None,
    ))
    assert result["kind"] == "evidence_memo"
    assert result["conclusions"] == [] and result["source_notes"] == ["ok"]


def test_slow_history_does_not_prevent_reading_the_original():
    class Source:
        async def get_case_history(self, number):
            await asyncio.sleep(10)

        async def read_act(self, act):
            return [{"page": 1, "text": "Текст доступного судебного документа."}]

    settings = Settings(history_case_timeout=0.01, history_case_limit=1, hydrate_limit=1)
    service = ResearchService(Source(), None, settings, lambda *_: None)
    acts = [{"id": "a", "number": "А27-1/2022", "pages": []},
            {"id": "b", "number": "А27-2/2022", "pages": []}]
    coverage = {}
    result = asyncio.run(service.prepare(acts, coverage))
    assert coverage["history_unavailable"] == ["А27-1/2022"]
    assert coverage["history_skipped_count"] == 1
    assert result[0]["pages"] and not result[1]["pages"]
