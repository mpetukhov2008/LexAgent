from copy import deepcopy

import pytest

from scripts.check_live_case import measure

CASE = "А27-2054/2022"
PAGE = "Учебная фраза из проверяемого акта."


@pytest.fixture
def sample():
    source = {"id": "act", "number": CASE, "pages": [{"page": 1, "text": PAGE}]}
    quote = {"id": "quote", "page": 1, "act_id": "act", "quote": PAGE, "text_verified": True}
    search = {
        "cases": [source], "evidence": [quote],
        "comparisons": [{"case_id": "act", "findings": [{"evidence_ids": ["quote"]}]}],
        "report": {"conclusions": [{"evidence_ids": ["quote"]}]},
    }
    run = {"status": "completed", "result": {"search": search}}
    events = [{"kind": "stage_done", "detail": {"stage": s}} for s in ("report", "critique")]
    return run, events, search


def test_live_acceptance_counts_locally_verified_page_and_result(sample):
    run, events, _ = sample
    actual = measure(run, events, CASE)
    assert actual["passed"]
    assert actual["verified_quotes"] == actual["source_linked_conclusions"] == 1
    assert actual["grounded_comparisons"] == 1


@pytest.mark.parametrize("defect", [
    "wrong_page", "not_exact", "unverified", "fake_ref", "empty_refs",
    "empty_report", "wrong_case", "source_failed", "too_many_acts", "critique_skipped",
])
def test_live_acceptance_does_not_count_partial_or_invalid_results_as_success(sample, defect):
    run, events, search = sample
    e = search["evidence"][0]
    c = search["report"]["conclusions"][0]
    if defect == "wrong_page":
        e["page"] = 2
    elif defect == "not_exact":
        e["quote"] += " Этого текста нет."
    elif defect == "unverified":
        e["text_verified"] = False
    elif defect == "fake_ref":
        c["evidence_ids"] = ["unknown"]
    elif defect == "empty_refs":
        c["evidence_ids"] = []
    elif defect == "empty_report":
        search["report"]["conclusions"] = []
    elif defect == "wrong_case":
        search["cases"][0]["number"] = "А27-1/2022"
    elif defect == "source_failed":
        search["coverage"] = {"remote_failed": True}
    elif defect == "too_many_acts":
        search["cases"] += [dict(deepcopy(search["cases"][0]), id=str(i)) for i in range(4)]
    elif defect == "critique_skipped":
        events.pop()
    assert not measure(run, events, CASE)["passed"]


def test_citation_from_different_act_does_not_improve_comparison_coverage(sample):
    run, events, search = sample
    search["cases"].append({"id": "other", "number": "А27-1/2022", "pages": []})
    search["comparisons"].append({"case_id": "other", "findings": [{"evidence_ids": ["quote"]}]})
    assert measure(run, events, CASE)["grounded_comparisons"] == 1
