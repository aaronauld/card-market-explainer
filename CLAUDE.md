# card-market-explainer

Explains why a Pokémon card's price moved, with cited sources. A learning-focused portfolio project for AI engineering roles. Owner: Aaron.

## What it does
Given a question like "why did Card X jump in March?", the system looks up the card's price history, retrieves documents about what happened around those dates (set announcements, reprints, tournament results, rotation or ban notices), and answers with citations.

It explains past moves. It does not predict prices or recommend purchases.

## Build order (do not skip ahead)
1. Weeks 1-8: plain RAG, written by hand with no LangChain or similar framework. Chunking, embeddings, pgvector retrieval, citations. Build the eval harness first.
2. Weeks 9-16: agentic version. The model chooses between price lookup and document search, and retries weak retrievals. Re-run the same evals and report the difference against plain RAG, including cost and latency.
3. Then: deploy on AWS, add tracing and cost tracking, CI that fails on eval regressions, README with a results table, demo video.

## Stack
Python, FastAPI, Postgres with pgvector (Docker Compose). Thin React UI later.

## Data
- Prices: historical prices come from tcgdex/price-history, cloned outside the repo (`PRICE_HISTORY_DIR` in `.env`) and loaded into the `prices` table. It covers Nov 2022 to Nov 2023 and May to Sep 2024 only; see `docs/data-notes.md` for gaps. Current prices can come from the TCGdex API (free, no key). tcgapi.dev's free tier has only 7 days of history from Mar 2025, so it is not the main source. Keep the source behind a small interface (`get_prices(card_ids)`) so it can be swapped.
- Cards: catalogue loaded from the TCGdex API into the `cards` table. Card IDs are TCGdex IDs, e.g. `swsh10-113`.
- Database: Postgres runs in Docker on host port 5433, because a local Windows Postgres uses 5432. Schema is in `src/ingest/schema.sql`.
- Embeddings: Voyage AI `voyage-4` (1024 dims) over plain HTTP in `src/retrieval/voyage.py`, key `VOYAGE_API_KEY` in `.env`. Chunks and vectors live in the `chunks` table (`strategy` column: `whole_doc` or `by_section`); load with `python -m src.ingest.load_chunks <strategy>`. Without a payment method Voyage allows 3 requests per minute, so batch texts into one request.
- Evals: `python -m src.evals.run_retrieval <bm25|vector|vector-sections|hybrid>`; record every measured run in `docs/results.md`. Hybrid (BM25 + vector with Reciprocal Rank Fusion, `src/retrieval/hybrid.py`) is what both answer pipelines use; on the current 28-question, 62-document set BM25 alone scores slightly higher (recall@5 0.78 vs 0.74). CI runs `python -m src.evals.check_regression` against `src/evals/baseline.json`.
- Agent: `src/agent/` is a hand-written tool-use loop (`tools.py`, `agent.py`); score it with `python -m src.evals.run_answers agent`. Current baseline for both pipelines: the 28-question, 62-document section of `docs/results.md`.
- Service: `src/api/main.py` (FastAPI; needs `API_KEY` and `MAX_DAILY_DOLLARS` in `.env`). Deployed privately on EC2, reached through an SSH tunnel; see `docs/deployment.md`.
- Answers: `src/generation/answer.py` (retrieve, add `price_context` from `src/prices.py`, ask Claude, extract `[doc-id]` citations). Claude is called through the official `anthropic` SDK in `src/generation/claude.py` (model `claude-opus-5-5`, key `ANTHROPIC_API_KEY` in `.env`). Score with `python -m src.evals.run_answers <retriever>` (fact recall via a Claude judge, citation checks in code, latency, cost); run outputs go to `data/runs/` (git-ignored, one file per run, timestamped). Answers vary between runs, so compare versions on several runs with `python -m src.evals.compare_runs "<glob of run files>"`, and only compare runs scored with the same answer key.
- Every **Answer must mention** fact in `docs/eval-questions.md` must be derivable from the prices and documents the system is given.
- Events: dated markdown files in `data/events/` with metadata (date, source URL, type, cards or sets mentioned). Sources: official announcements, public tournament results, Bulbapedia (non-commercial licence, credit it).
- Raw price data and `.env` must never be committed. Check data licensing before publishing anything derived from a source.

## Eval design
`docs/eval-questions.md` holds labelled price spikes: card, approximate date, the real cause, and how it is known. At least 40% need two sources. Retrieval is scored by whether the right event documents come back (recall@k); answers by whether they cite the true cause.

## Working rules
- Aaron is learning: explain choices briefly, prefer simple code he can follow, and write core RAG pieces by hand.
- Do not add dependencies or frameworks without saying why.
- Do not claim results that have not been measured.
- Stay inside scope: no price-prediction features, no scraping of sites that forbid it.

## Layout
- `src/ingest/` data collection and loading
- `src/api/` FastAPI service
- `data/events/`, `data/prices/` (prices are git-ignored)
- `docs/` data notes and eval questions
- `scripts/` one-off utilities
- `loadtest/` k6 load tests against a copy of the API with Claude and Voyage stubbed (`mock_main.py`); results, commands and caveats in `loadtest/RESULTS.md`
