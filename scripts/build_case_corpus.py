"""Download a bounded, reproducible case corpus; originals stay outside Git."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent import AgentError  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import Store  # noqa: E402
from app.library import Library  # noqa: E402
from app.postgres import PostgresStore  # noqa: E402
from app.sources import ParserClient, date_key  # noqa: E402


def prioritize(acts, target=None):
    if not target:
        return acts
    wanted = date_key(target["date"])
    return sorted(acts, key=lambda a: (
        date_key(a.get("date", "")) == wanted,
        a.get("instance") == target["instance"],
        any(word in a.get("kind", "").casefold() for word in ("решени", "постановлен")),
        date_key(a.get("date", "")),
    ), reverse=True)


async def build(numbers, limit, output, per_case_limit=None, targets=None):
    settings = Settings.from_env()
    if not settings.parser_api_key:
        print("Настройте PARSER_API_KEY в локальном .env", file=sys.stderr)
        return 2
    source = ParserClient(settings)
    store = (
        PostgresStore(settings.database_url) if settings.database_url else Store(settings.database)
    )
    library, documents, histories, warnings = Library(store), [], {}, []
    progress = {}
    for number in numbers:
        print(f"Дело {number}: получение истории", flush=True)
        if len(documents) >= limit or source.calls >= settings.source_max_calls:
            progress[number] = {"status": "not_attempted_budget", "imported": 0}
            continue
        try:
            acts, history = await source.get_case_history(number)
        except AgentError as exc:
            progress[number] = {"status": "source_error", "imported": 0}
            warnings.append(f"{number}: {exc}")
            continue
        histories[number] = history
        warnings.extend(f"{number}: {w}" for w in history.get("warnings", []))
        target = (targets or {}).get(number)
        selected = prioritize(acts, target)
        if per_case_limit is not None:
            selected = selected[:per_case_limit]
        imported, usable, attempted = 0, 0, 0
        for act in selected:
            if len(documents) >= limit or source.calls >= settings.source_max_calls:
                break
            attempted += 1
            try:
                act["pages"] = await source.read_act(act)
            except AgentError as exc:
                act["read_error"] = str(exc)
                warnings.append(f"{number}: {exc}")
            if act.get("document_sha256"):
                try:
                    library.save(act)
                except AgentError as exc:
                    warnings.append(f"{number}: {exc}")
                    continue
                if act["id"] not in {a["id"] for a in documents}:
                    documents.append(act)
                    imported += 1
                    if any(p["text"].strip() for p in act.get("pages", [])):
                        usable += 1
        progress[number] = {"status": "usable_text_imported" if usable else "no_usable_text",
                            "available": len(acts), "attempted": attempted, "imported": imported,
                            "usable": usable, "document_limit_reached": attempted < len(acts),
                            "history_complete": history.get("history_complete", False),
                            "reviewed_act_metadata_target": target,
                            "reviewed_act_match_confirmed": False}
        print(f"Дело {number}: текстов {usable}, найдено актов {len(acts)}", flush=True)
    result = {
        "schema_version": "case-corpus-1",
        "expert_confirmed": False,
        "assigned_reviewer": "participant_5",
        "source_calls": source.calls,
        "histories": histories,
        "per_case": progress,
        "acts": documents,
        "warnings": warnings,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"documents": len(documents), "source_calls": source.calls,
                      "cases_with_text": sum(p.get("usable", 0) > 0 for p in progress.values()),
                      "requested_cases": len(numbers), "expert_confirmed": False,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if all(progress[n].get("usable", 0) > 0 for n in numbers) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    batch = parser.add_mutually_exclusive_group(required=True)
    batch.add_argument("--case", action="append", dest="numbers")
    batch.add_argument("--pilot", action="store_true", help="Load the reviewed pilot case list")
    parser.add_argument("--limit", type=int, choices=range(1, 101))
    parser.add_argument("--per-case-limit", type=int, choices=range(1, 101))
    parser.add_argument("--out", type=Path, default=ROOT / "data/corpus/cases.json")
    args = parser.parse_args()
    targets = None
    if args.pilot:
        manifest = json.loads((ROOT / "eval/pilot/reviewed_cases_v2.json").read_text(
            encoding="utf-8"))
        targets = {c["number"]: {"date": c["date"], "instance": c["instance"]}
                   for c in manifest["cases"]}
        numbers = list(targets)
    else:
        numbers = list(dict.fromkeys(args.numbers))
    return asyncio.run(build(numbers, args.limit or (20 if args.pilot else 8), args.out,
                             args.per_case_limit or (2 if args.pilot else None), targets))


if __name__ == "__main__":
    raise SystemExit(main())
