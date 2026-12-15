"""One real model request with a single PDF page; no Parser or database."""
import asyncio
import sys
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import AgentError, YandexProvider  # noqa: E402
from app.agents.tool_research import ResearchAgent  # noqa: E402
from app.config import Settings  # noqa: E402
from app.contracts import ResearchRequest  # noqa: E402


async def main(pdf):
    path = Path(pdf).expanduser()
    if not path.is_file():
        raise SystemExit("PDF_NOT_FOUND")
    page = (PdfReader(path).pages[0].extract_text() or "").strip()[:6000]
    if not page:
        raise SystemExit("PAGE_1_HAS_NO_TEXT")
    payload = ResearchRequest(
        intake={}, request="Выбери один дословный фрагмент, описывающий предмет спора.",
        acts=[{"id": "test-act", "number": "А27-2054/2022",
               "pages": [{"page": 1, "text": page}]}],
    )
    try:
        result = await ResearchAgent(YandexProvider(Settings.from_env())).research(payload)
    except AgentError as exc:
        raise SystemExit(str(exc)) from None
    verified = sum(e.page == 1 and e.text_verified and e.quote in page for e in result.evidence)
    print("VERIFIED_QUOTES:", verified)
    return 0 if verified else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: smoke_research_one_page.py FILE.pdf")
    raise SystemExit(asyncio.run(main(sys.argv[1])))
