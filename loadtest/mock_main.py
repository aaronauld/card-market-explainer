"""The real API with Claude and Voyage replaced by stubs, for load testing only.

Run with: uvicorn loadtest.mock_main:app --host 0.0.0.0 --port 8000

What is stubbed:
- Claude: every agent run plays the same script of 3 calls.
  Call 1 asks for get_price_summary + search_documents, call 2 asks for one more
  search_documents, call 3 writes the final answer. Each call sleeps for a fixed time.
  This matches the traced runs of 2026-11-01 (answers-agent-2026-11-01-1221/1228):
  2.86 Claude calls, ~1 price lookup and ~2 searches per question; non-final calls
  had a median of 2.22-2.30 s, the final call a median of 5.51-5.59 s.
- Voyage embeddings: a fixed sleep, then a deterministic fake 1024-dim vector.
  The whole real search step (embedding + pgvector + BM25) had a median of 0.43-0.46 s.

Everything else is the real code: FastAPI, the API key check, the budget lock,
the agent loop and tool dispatch, BM25, RRF, and every Postgres query.
Sleeps use time.sleep because the real clients (anthropic SDK, urllib) block a thread too.
"""
import hashlib
import itertools
import math
import os
import random
import time
from types import SimpleNamespace

CLAUDE_TOOL_ROUND_SECONDS = float(os.environ.get("MOCK_CLAUDE_TOOL_ROUND_S", "2.25"))
CLAUDE_FINAL_SECONDS = float(os.environ.get("MOCK_CLAUDE_FINAL_S", "5.5"))
VOYAGE_SECONDS = float(os.environ.get("MOCK_VOYAGE_S", "0.4"))

# Hard cap on real paid calls: refuse to start if real keys are visible.
from src.ingest.common import read_env  # noqa: E402

_env = read_env()
for _name in ("ANTHROPIC_API_KEY", "VOYAGE_API_KEY"):
    if _env.get(_name):
        raise SystemExit(f"{_name} is set: the load-test app must run without real API keys")

_request_numbers = itertools.count()


def fake_embed(texts, input_type, api_key):
    """Sleep like one Voyage request, then return a unit vector seeded by the text."""
    time.sleep(VOYAGE_SECONDS)
    vectors = []
    for text in texts:
        seed = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], 16)
        rng = random.Random(seed)
        vector = [rng.gauss(0, 1) for _ in range(1024)]
        norm = math.sqrt(sum(x * x for x in vector))
        vectors.append([x / norm for x in vector])
    return vectors


def _block(**fields):
    return SimpleNamespace(**fields)


class FakeClaude:
    """Stands in for src.generation.claude.Claude. Only create() is used by the API."""

    def __init__(self, *args, **kwargs):
        pass

    def create(self, system, messages, tools=None, max_tokens=16000):
        # Which round is this? One user message at the start, then a pair per round.
        round_number = (len(messages) - 1) // 2
        question = messages[0]["content"]
        card = question.split("<card>\n", 1)[1].split(",", 1)[0] if "<card>" in question else ""
        move_date = question.split("<move_date>\n", 1)[1].split("\n", 1)[0]
        card_id = question.split(", id ", 1)[1].split(",", 1)[0] if ", id " in question else ""
        variant = question.rsplit("variant ", 1)[1].split("\n", 1)[0]
        # A unique suffix per request: real queries are written by Claude and rarely repeat,
        # so the vector search's query cache should miss here as it would in production.
        unique = next(_request_numbers)
        usage = SimpleNamespace(input_tokens=0, output_tokens=0,
                                cache_read_input_tokens=0, cache_creation_input_tokens=0)

        if round_number == 0:
            time.sleep(CLAUDE_TOOL_ROUND_SECONDS)
            content = [
                _block(type="tool_use", id=f"t{unique}a", name="get_price_summary",
                       input={"card_id": card_id, "variant": variant, "around_date": move_date}),
                _block(type="tool_use", id=f"t{unique}b", name="search_documents",
                       input={"query": f"{card} tournament results {move_date} #{unique}"}),
            ]
            return SimpleNamespace(content=content, stop_reason="tool_use", usage=usage)
        if round_number == 1:
            time.sleep(CLAUDE_TOOL_ROUND_SECONDS)
            content = [_block(type="tool_use", id=f"t{unique}c", name="search_documents",
                              input={"query": f"{card} set release {move_date} #{unique}"})]
            return SimpleNamespace(content=content, stop_reason="tool_use", usage=usage)

        time.sleep(CLAUDE_FINAL_SECONDS)
        text = "Load-test stub answer. [2023-11-19-laic-2023-results]"
        return SimpleNamespace(content=[_block(type="text", text=text)],
                               stop_reason="end_turn", usage=usage)


# Patch before the API module is imported, so it picks up the stubs.
import src.generation.claude  # noqa: E402
import src.retrieval.vector  # noqa: E402

src.generation.claude.Claude = FakeClaude
src.retrieval.vector.embed = fake_embed

from src.api.main import app  # noqa: E402,F401


# Optional memory diagnosis: MOCK_TRACEMALLOC=1 records where Python allocates memory,
# and GET /debug/memory returns the 15 source lines holding the most live memory.
# Only in this load-test app; the real API has no such route.
if os.environ.get("MOCK_TRACEMALLOC") == "1":
    import tracemalloc

    tracemalloc.start()

    @app.get("/debug/memory")
    def debug_memory():
        snapshot = tracemalloc.take_snapshot()
        top = snapshot.statistics("lineno")[:15]
        total = sum(stat.size for stat in snapshot.statistics("filename"))
        return {
            "fake_claude_calls": next(_request_numbers),  # 3 per finished request
            "traced_mb": round(total / 1e6, 1),
            "top": [{"where": str(stat.traceback), "mb": round(stat.size / 1e6, 2),
                     "blocks": stat.count} for stat in top],
        }
