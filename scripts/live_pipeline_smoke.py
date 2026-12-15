"""Explicit paid/quota-consuming YandexGPT Pro 5.1 smoke test on synthetic materials only.

Uses an in-memory source substitute, not fabricated live judicial search results.
"""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import AgentError, IntakeAgent, YandexProvider  # noqa: E402
from app.agents.semantic_critic import SemanticCritic  # noqa: E402
from app.agents.tool_research import ResearchAgent  # noqa: E402
from app.budget import BudgetedProvider  # noqa: E402
from app.config import Settings  # noqa: E402
from app.pipeline import SearchPipeline  # noqa: E402
from app.schemas import Intake  # noqa: E402


class SyntheticSource:
    async def search(self, query):
        return [
            {
                "id": "synthetic-1",
                "number": "УЧЕБНЫЙ ПРИМЕР — НЕ СУДЕБНОЕ ДЕЛО",
                "court": "Синтетический источник",
                "date": "",
                "kind": "Тест",
                "file_url": "",
                "case_url": "",
                "appeal_status": "Не применимо: тест",
                "provenance": "synthetic",
                "pages": [
                    {
                        "page": 1,
                        "text": "Учебный материал, не судебный акт. "
                        "В вымышленной ситуации продавец "
                        "самостоятельно разместил фотографии товара на Ozon. Принадлежность "
                        "исключительных прав подтверждалась договором с фотографом. "
                        "Размещение фиксировалось протоколом осмотра. "
                        "Эти предложения используются только для проверки "
                        "инструментов и цитат.",
                    }
                ],
            }
        ], {"source": "synthetic", "total": 1, "pages": 1}


async def main():
    settings = Settings.from_env()
    payload = Intake.model_validate_json(
        (ROOT / "samples/complete.json").read_text(encoding="utf-8")
    ).model_dump()
    if not settings.yandex_ready:
        raise SystemExit("YandexGPT Pro 5.1 is not configured in .env")
    payload.update(mode="yandex", consent_to_yandex=True, documents=[])
    events, budget = [], {}

    def emit(kind, detail):
        events.append({"kind": kind, "detail": detail})
        print(kind, detail.get("stage", ""), detail.get("tool", ""), flush=True)

    provider = BudgetedProvider(YandexProvider(settings), budget,
                                settings.total_model_calls, lambda: None)
    try:
        intake = await asyncio.wait_for(
            IntakeAgent(payload, settings, provider=provider).run(
                lambda state, kind, detail: emit(kind, detail)),
            timeout=settings.run_timeout,
        )
        if intake["questions"]:
            raise SystemExit("Intake needs clarification: inspect the model tool trace.")
        result = await asyncio.wait_for(
            SearchPipeline(settings, source=SyntheticSource(), provider=provider,
                           research_agent=ResearchAgent(provider, emit),
                           critic_agent=SemanticCritic(provider, emit)).run(payload, intake, emit),
            timeout=settings.run_timeout,
        )
    except asyncio.TimeoutError:
        raise SystemExit("Model smoke test timed out") from None
    except AgentError as exc:
        raise SystemExit(str(exc)) from None
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data/yandex-pipeline-smoke.json").write_text(
        json.dumps({"synthetic_sources": True, "intake": intake, "result": result,
                    "events": events, "execution_budget": budget}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if (not result.get("evidence") or not result.get("comparisons")
            or "critique" not in result or not (result.get("report") or {}).get("summary")):
        raise SystemExit("Not all stages reached; review data/yandex-pipeline-smoke.json")
    print("YandexGPT pipeline reached all stages on synthetic input; legal quality not measured.")


if __name__ == "__main__":
    asyncio.run(main())
