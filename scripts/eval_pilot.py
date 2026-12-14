"""Run the AI-reviewed pilot locally on summaries or an imported corpus."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.pilot_eval import evaluate_pilot  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acts", type=Path, help="Local output of build_case_corpus.py")
    parser.add_argument("--out", type=Path, default=ROOT / "data/eval/pilot.json")
    args = parser.parse_args()
    try:
        manifest = (ROOT / "eval/pilot/reviewed_cases_v2.json").read_bytes()
        labels = (ROOT / "eval/pilot/ai_tasks_v2.json").read_bytes()
        acts = json.loads(args.acts.read_text(encoding="utf-8"))["acts"] if args.acts else None
        report = evaluate_pilot(json.loads(manifest), json.loads(labels), acts)
        report["manifest_sha256"] = hashlib.sha256(manifest).hexdigest()
        report["labels_sha256"] = hashlib.sha256(labels).hexdigest()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError):
        print("Проверка не выполнена: корпус отсутствует, неполон или некорректен.",
              file=sys.stderr)
        return 2
    print(json.dumps({"reference_mode": report["reference_mode"],
                      "annotation": report["annotation"], "case_count": report["case_count"],
                      "splits": {k: {"tasks": v["tasks"],
                                 "variants": {n: {m: x for m, x in r.items() if m != "results"}
                                              for n, r in v["variants"].items()}}
                                 for k, v in report["splits"].items()}},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
