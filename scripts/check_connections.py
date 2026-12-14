"""Explicit read-only API checks. Credentials and upstream response text are never printed."""

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import AgentError, YandexProvider  # noqa: E402
from app.config import Settings  # noqa: E402
from app.sources import ParserClient  # noqa: E402


async def main():
    settings = Settings.from_env()
    result = {}
    try:
        await YandexProvider(settings).check()
        result["yandex"] = "YandexGPT Pro 5.1 OK (native function call)"
    except AgentError as exc:
        result["yandex"] = str(exc)
    try:
        result["parser"] = await ParserClient(settings).diagnose()
    except AgentError as exc:
        result["parser"] = str(exc)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    parser = result.get("parser")
    return 0 if (result["yandex"].startswith("YandexGPT Pro 5.1 OK")
                 and isinstance(parser, dict)
                 and all(parser.get(name, {}).get("ok") for name in ("kad", "ras"))) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
