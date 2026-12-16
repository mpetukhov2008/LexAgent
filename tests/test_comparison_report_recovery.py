import asyncio
import json

import httpx
import pytest

from app.agent import YandexProvider
from app.agents.comparison import ComparisonAgent
from app.agents.report import ReportAgent
from app.budget import BudgetedProvider
from app.config import Settings
from app.research_service import ResearchService


def provider(handler):
    return YandexProvider(
        Settings(api_key="mock-key", folder_id="folder"), httpx.MockTransport(handler),
    )


def reply(value):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": json.dumps(value, ensure_ascii=False)}}],
    })


def contexts(request, name):
    body = json.loads(request.content)
    assert "tools" not in body
    assert body["response_format"]["json_schema"]["name"] == name
    return json.loads(body["messages"][1]["content"])


def quote(i, act="a"):
    return {"id": f"ev{i}", "act_id": act, "page": i, "text_verified": True,
            "quote": f"Проверенный текст из судебного акта на странице {i}."}


def report_result(api, evidence=None):
    events = []
    result = asyncio.run(ReportAgent(api).run(
        {}, [], evidence or [quote(1)], {}, lambda _, detail: events.append(detail),
    ))
    return result, events


def test_all_four_selected_acts_can_be_downloaded_without_expanding_the_list():
    class Source:
        def __init__(self):
            self.read = []

        async def read_act(self, act):
            self.read.append(act["id"])
            return [{"page": 1, "text": "Решение по учебному делу."}]

    source = Source()
    candidates = [{"id": str(i), "number": f"А27-{i}/2022", "pages": []}
                  for i in range(1, 7)]
    coverage = {}
    acts = asyncio.run(ResearchService(source, None, Settings(), lambda *_: None).prepare(
        candidates, coverage,
    ))
    assert len(acts) == len(source.read) == coverage["analysis_act_limit"] == 4
    assert all(a["pages"] for a in acts)


def test_comparison_is_per_act_and_never_uses_foreign_refs():
    def handle(request):
        context = contexts(request, "grounded_comparison")
        aid = context["act"]["id"]
        assert all(q["quote"] == (quote(1) if aid == "a" else quote(2))["quote"]
                   for q in context["quotes"])
        return reply({
            "relevance": "high", "perspective": "unknown", "findings": [
                {"text": "Акт касается способа размещения фотографии.", "relation": "similarity",
                 "dimension": "placement", "refs": [1 if aid == "a" else 99]},
            ],
        })

    events = []
    result = asyncio.run(ComparisonAgent(provider(handle)).run(
        {}, [{"id": "a"}, {"id": "b"}, {"id": "c"}],
        [quote(1), quote(2, "b")], lambda _, detail: events.append(detail),
    ))
    assert len(result["comparisons"]) == 1
    assert result["comparisons"][0]["findings"][0]["evidence_ids"] == ["ev1"]
    assert result["unassessed_act_ids"] == ["b", "c"]
    assert len(events) == 2


def test_report_recovers_from_http_400_and_uses_smaller_packet():
    sizes = []

    def handle(request):
        context = contexts(request, "grounded_report")
        sizes.append(len(context["evidence"]))
        if len(sizes) == 1:
            return httpx.Response(400, text="private diagnostic")
        return reply({"conclusions": [
            {"text": "Предварительный тезис с корректной ссылкой на акт.", "refs": [1]},
            {"text": "Тезис по цитате вне текущего пакета.", "refs": [12]},
        ]})

    result, events = report_result(provider(handle), [quote(i) for i in range(1, 13)])
    assert sizes == [12, 6]
    assert len(result["conclusions"]) == 1
    assert result["conclusions"][0]["evidence_ids"] == ["ev1"]
    assert events[0]["diagnostic"] == "request_rejected"
    assert "HTTP 400" in events[0]["message"] and "private" not in str(events)


@pytest.mark.parametrize(("http_status", "diagnostic"), [(401, "auth"), (429, "quota")])
def test_report_does_not_retry_authentication_or_quota(http_status, diagnostic):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(http_status, text="private")

    result, events = report_result(provider(handle))
    assert len(calls) == 1
    assert result["kind"] == "evidence_memo" and result["source_notes"] == ["ev1"]
    assert events[0]["diagnostic"] == diagnostic
    assert str(http_status) in result["missing_evidence"][0]


def test_report_distinguishes_invalid_json_and_unknown_refs():
    drafts = iter(["bad format", {"conclusions": [
        {"text": "Тезис с выдуманной ссылкой на судебный акт.", "refs": [99]},
    ]}])
    result, events = report_result(provider(lambda _: reply(next(drafts))))
    assert [e["diagnostic"] for e in events] == ["report_format", "report_references"]
    assert result["conclusions"] == [] and result["source_notes"] == ["ev1"]


def test_report_budget_failure_is_distinct_and_never_reaches_transport():
    def forbidden(_):
        pytest.fail("No network call is allowed after exhausting the budget")

    wrapped = BudgetedProvider(provider(forbidden), {"model_calls": 1}, 1, lambda: None)
    result, events = report_result(wrapped)
    assert result["kind"] == "evidence_memo" and events[0]["diagnostic"] == "budget"


def test_four_grounded_comparisons_take_exactly_four_calls():
    calls = []

    def handle(request):
        context = contexts(request, "grounded_comparison")
        calls.append(context["act"]["id"])
        return reply({
            "relevance": "medium", "perspective": "unknown", "findings": [
                {"text": "Материалы касаются размещения фотографии.", "relation": "similarity",
                 "dimension": "placement", "refs": [1]},
            ],
        })

    ids = ["a", "b", "c", "d"]
    result = asyncio.run(ComparisonAgent(provider(handle)).run(
        {}, [{"id": a} for a in ids], [quote(i, a) for i, a in enumerate(ids, 1)],
        lambda *_: None,
    ))
    assert calls == ids and not result["incomplete"]
    assert [row["findings"][0]["evidence_ids"] for row in result["comparisons"]] == [
        ["ev1"], ["ev2"], ["ev3"], ["ev4"],
    ]
