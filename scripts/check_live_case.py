"""Exercise the local API and real providers using a disposable SQLite workspace."""

import argparse
import json
import re
import sys
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def measure(run, events, case):
    search = (run.get("result") or {}).get("search") or {}
    acts = {a["id"]: a for a in search.get("cases", [])}
    quotes = {e["id"]: e for e in search.get("evidence", [])}
    pages = {
        (aid, page["page"]): page["text"]
        for aid, act in acts.items() for page in act.get("pages", [])
    }
    checked = {
        identity for identity, e in quotes.items()
        if e.get("text_verified") is True
        and e.get("quote")
        and e["quote"] in pages.get((e.get("act_id"), e.get("page")), "")
    }
    conclusions = (search.get("report") or {}).get("conclusions", [])
    grounded = sum(bool(c.get("evidence_ids")) and set(c["evidence_ids"]) <= checked
                   for c in conclusions)
    compared = {
        c["case_id"] for c in search.get("comparisons", [])
        if c["case_id"] in acts and any(
            f.get("evidence_ids") and all(
                i in checked and quotes[i]["act_id"] == c["case_id"] for i in f["evidence_ids"]
            ) for f in c.get("findings", [])
        )
    }
    steps = {e.get("detail", {}).get("stage") for e in events if e.get("kind") == "stage_done"}
    coverage = search.get("coverage") or {}
    result = {
        "case": case, "status": run["status"], "acts": len(acts),
        "acts_with_pages": sum(bool(a.get("pages")) for a in acts.values()),
        "matched_case": any(a.get("number") == case for a in acts.values()),
        "verified_quotes": len(checked), "quotes": len(quotes),
        "grounded_comparisons": len(compared), "conclusions": len(conclusions),
        "source_linked_conclusions": grounded,
        "critique_finished": "critique" in steps,
        "report_finished": "report" in steps,
        "search_source_failed": coverage.get("remote_failed") is True,
    }
    result["passed"] = bool(
        run["status"] == "completed" and result["matched_case"]
        and not result["search_source_failed"]
        and 0 < len(acts) <= 4 and len(checked) == len(quotes)
        and grounded > 0 and grounded == len(conclusions)
        and result["critique_finished"] and result["report_finished"]
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="А27-2054/2022")
    parser.add_argument("--platform", choices=["Wildberries", "Ozon"], default="Wildberries")
    parser.add_argument("--timeout", type=int, default=360)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    case = args.case.strip().upper().replace("A", "А")
    if not re.fullmatch(r"А\d{1,3}-\d{1,8}/\d{4}", case):
        parser.error("Нужен номер арбитражного дела формата А27-2054/2022")
    settings = Settings.from_env()
    if not settings.yandex_ready or not settings.parser_api_key:
        print("Для живой проверки нужны локальные настройки обоих API.", file=sys.stderr)
        return 2
    payload = json.loads((ROOT / "samples" / "complete.json").read_text(encoding="utf-8"))
    payload.update(
        title="Контрольный поиск " + case, narrative=payload["narrative"].replace(
            "Ozon", args.platform,
        ), documents=[], mode="yandex", search_enabled=True,
        consent_to_yandex=True, search_query=case,
    )
    start = time.monotonic()
    with TemporaryDirectory(prefix="dovod-live-") as work:
        state = replace(settings, database=Path(work) / "acceptance.sqlite3",
                        document_dir=Path(work) / "originals", worker_enabled=True)
        with TestClient(create_app(state)) as client:
            response = client.post("/api/runs", json=payload,
                                   headers={"Idempotency-Key": "local-acceptance"})
            if response.status_code not in (200, 201):
                print(f"Локальный API отклонил запуск: HTTP {response.status_code}")
                return 2
            route = "/api/runs/" + response.json()["id"]
            while True:
                run = client.get(route).json()
                if run["status"] not in ("queued", "running"):
                    break
                if time.monotonic() - start > args.timeout:
                    print("Истекло время контрольного запуска.")
                    return 2
                time.sleep(0.5)
            metrics = measure(run, client.get(route + "/export").json()["events"], case)
    metrics["elapsed_seconds"] = round(time.monotonic() - start, 1)
    value = json.dumps(metrics, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(value + "\n", encoding="utf-8")
    print(value)
    return 0 if metrics["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
