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
        context = json.loads(body["messages"][1]["content"])
        assert context["evidence"] == [{"text_verified": True, "ref": 1}]
        return model_reply({"conclusions": [
            {"text": "Допустимый предварительный вывод", "refs": [1]},
            {"text": "Заблокированный предварительный вывод", "refs": [2]},
            {"text": "Тезис с выдуманной ссылкой", "refs": [99]},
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


def test_case_history_does_not_expand_the_four_act_shortlist():
    def act(i):
        return {"id": str(i), "number": "А27-1/2022", "file_url": f"https://example.test/{i}",
                "pages": [{"page": 1, "text": "Учебный текст судебного акта."}]}

    class Source:
        async def get_case_history(self, number):
            siblings = [act(i) for i in range(1, 21)]
            return siblings, {
                "number": number, "history_complete": True, "scope": "test", "checked_at": "",
                "legal_finality_verified": False, "truncated": False, "links": [],
                "act_ids": [a["id"] for a in siblings],
            }

    coverage = {}
    settings = Settings()
    service = ResearchService(Source(), None, settings, lambda *_: None)
    prepared = asyncio.run(service.prepare([act(0)], coverage))
    assert len(prepared) == settings.analysis_act_limit == 4
    assert settings.research_acts == 8
    assert coverage["analysis_omitted_acts"] == 17


def test_comparison_step_limit_preserves_verified_results_and_reaches_critic(monkeypatch):
    from app.agents import comparison
    from app.agents.runtime import ToolStepLimit
    from app.contracts import ResearchResponse, ReviewResult
    from app.pipeline import SearchPipeline
    from tests.test_roles_v2 import Script, material

    acts, evidence = material()
    identity = evidence[0]["id"]

    async def exhausted(provider, instruction, tools, handle, emit, stage):
        await handle("inspect_cases", tools["inspect_cases"][0]())
        await handle("read_evidence", tools["read_evidence"][0](evidence_ids=[identity]))
        await handle("record_comparisons", tools["record_comparisons"][0](comparisons=[{
            "case_id": acts[0]["id"], "findings": [{
                "dimension": "placement", "relation": "similarity",
                "text": "Учебное совпадение", "evidence_ids": [identity],
            }],
        }]))
        raise ToolStepLimit("comparison: исчерпан лимит действий")

    class Source:
        async def search(self, query):
            return acts, {"source": "synthetic"}

    class Research:
        async def research(self, request):
            return ResearchResponse(evidence=evidence)

    class Critic:
        async def review(self, request):
            assert request.coverage["comparison_incomplete"]
            assert request.comparisons[0].findings[0].evidence_ids == [identity]
            return ReviewResult(verdict="insufficient")

    monkeypatch.setattr(comparison, "tool_loop", exhausted)
    provider = Script([
        ("inspect_context", {}),
        ("submit_result", {"query": "Ozon фотографии", "rationale": "Учебный сценарий"}),
        ("get_verified_materials", {}), ("finish_report", {}),
    ])

    async def run():
        payload = sample()
        intake = await IntakeAgent(payload, Settings()).run(lambda *_: None)
        payload["mode"] = "yandex"
        return await SearchPipeline(Settings(), source=Source(), provider=provider,
                                    research_agent=Research(), critic_agent=Critic()).run(
            payload, intake, lambda *_: None
        )

    result = asyncio.run(run())
    assert result["critique"]["verdict"] == "insufficient"
    assert result["comparisons"] and result["evidence"]
