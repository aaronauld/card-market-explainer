# Load test results (2026-12-02)

Every number below comes from the k6 summaries and server metrics in `loadtest/results/`. Each configuration was run **once**, so there is no run-to-run spread. Treat small differences (a few percent) as noise.

## Summary

With Claude and Voyage replaced by stubs that sleep for 10.8 s per request (the latency measured in earlier real runs), `/explain` stopped scaling at 50 concurrent users. Throughput flattened at 3.70 requests/s while CPU stayed at about 11%. A py-spy dump showed why: all 40 of Starlette's default worker threads were busy waiting. Making the thread limit configurable and setting it to 512 raised maximum throughput from 3.70 to 22.97 requests/s, and moved the breaking point from 50 to 500 users. At 500 users the server then ran out of memory, and Postgres refused connections because the code opens a new connection per query.

A second fix (2026-12-05) shared a pool of at most 20 Postgres connections across requests. Postgres refusals fell from 402 to 0. The unknown-card endpoint went from about 118 to 544 requests/s, and it stayed under the breaking threshold up to 500 users (p95 1.23 s, 0 errors). At 500 users, `/explain` still runs out of memory.

A third fix (also 2026-12-05) limited the vector search's query cache, which tracemalloc showed was holding every query vector forever. In a 20-minute soak at 100 users, API memory went from 151.8 to 1,041.4 MB before the fix and from 140.1 to 148.4 MB after it. `/explain` now handles 500 users with 0 errors at 45.93 requests/s, a p95 of 11.07 s against 10.8 s of stubbed time, and API memory of at most 221 MB.

## Environment

| | |
|---|---|
| Server | AWS EC2 `t4g.small` (2 vCPU Arm, 1,834 MB RAM, no swap), us-east-1, Ubuntu 24.04.5, kernel 7.0.0-1014-aws, Docker 29.1.3 |
| Service | `src/api/main.py`, one uvicorn worker, Python 3.14.10, FastAPI 0.165.0, Starlette 1.10.0, anyio 4.16.0, uvicorn 0.55.0, psycopg 3.3.9 |
| Database | Postgres 16.15 + pgvector in Docker on the same server, `max_connections` = 100 |
| Dataset | 16,329 cards, 2,218,942 daily price rows, 62 event documents (62 `whole_doc` chunks with 1024-dim vectors) |
| Load generator | k6 v1.0.0 in Docker on the **same server**, against `127.0.0.1:8002`. Its CPU is reported in each table. |
| Load model | Closed loop: each virtual user (VU) sends its next request as soon as the last one ends, with no think time. Each level: 30 s ramp, then a hold (3 min for `/explain`, 1 min otherwise). k6 times out requests after 60 s. |
| Requests | The 28 eval questions from `docs/eval-questions.md`, picked at random (`loadtest/requests.json`) |

### What is mocked and what is real

Mocked in `loadtest/mock_main.py` (production code is untouched; this file patches it before import):

- **Claude (Anthropic API):** every request gets the same 3-call script:
  1. a call that asks for `get_price_summary` and `search_documents` (sleeps 2.25 s)
  2. a call that asks for one more `search_documents` (sleeps 2.25 s)
  3. a call that writes the answer (sleeps 5.5 s)

  The sleeps and call counts come from the traced real runs of 2026-11-01: 2.86 Claude calls per question, a median of 2.22–2.30 s for calls that asked for tools, and 5.51–5.59 s for the final call. Token counts are reported as 0, so cost is $0 and the daily budget check never triggers.
- **Voyage embeddings:** sleeps 0.4 s, then returns a deterministic fake 1024-dim vector. In real runs the whole search step had a median of 0.43–0.46 s.
- The stub's search queries are unique per request, because real queries are written by Claude and rarely repeat. So the vector search's in-memory query cache misses, as it would in production.
- The app refuses to start if a real Anthropic or Voyage key is visible, so no paid API was called.

**Real:** FastAPI routing, the API-key check, the budget lock, the agent loop and tool dispatch, BM25, RRF fusion, and every Postgres query (card lookup, card label, price summary, pgvector search).

**Not involved:** tcgapi.dev and the TCGdex API. The service never calls either at request time, because prices and cards come from Postgres.

Total mocked time per `/explain` request is 2.25 + 2.25 + 5.5 + 2 × 0.4 = **10.8 s**. **p95 overhead** = p95 latency − 10.8 s, i.e. time the service added on top of the stubs.

### Breaking-point threshold

- `/explain`: the first level where **p95 overhead > 2 s or errors > 1%**. Raw p95 can't use a 2 s threshold, because the mocked work alone is 10.8 s.
- `/explain` with an unknown card, and `/health` (no mocked work): the first level where **p95 > 2 s or errors > 1%**.

## Baseline vs after: `/explain`

Baseline uses Starlette's default of 40 worker threads. After sets `THREAD_LIMIT=512`. RPS = requests started in the steady window ÷ its length (165 s). Errors at 250–500 VUs are k6's 60 s timeouts unless noted.

| VUs | Baseline RPS | Baseline p50 / p95 / p99 s | Baseline errors | After RPS | After p50 / p95 / p99 s | After errors |
|---|---|---|---|---|---|---|
| 10 | 0.92 | 10.84 / 10.85 / 10.85 | 0.00% | 0.92 | 10.84 / 10.85 / 10.85 | 0.00% |
| 25 | 2.31 | 10.84 / 10.85 / 10.85 | 0.00% | 2.31 | 10.84 / 10.85 / 10.85 | 0.00% |
| 50 | 3.70 | 13.83 / 13.85 / 13.86 | 0.00% | 4.62 | 10.84 / 10.85 / 10.85 | 0.00% |
| 100 | 3.68 | 27.14 / 27.71 / 27.73 | 0.00% | 9.24 | 10.85 / 10.85 / 10.86 | 0.00% |
| 250 | 4.22* | 60.00 / 60.00 / 60.00 | 100.00% | 22.97 | 10.87 / 10.96 / 11.03 | 0.00% |
| 500 | 8.68* | 60.00 / 60.00 / 60.00 | 100.00% | 9.26 | invalid† | 36.19% |

\* Every one of these requests timed out, so this is the rate k6 gave up on requests, not the rate they were served.
† The host ran out of memory during this stage, see below. k6 itself stalled, which is how it recorded latencies above its own 60 s timeout (p95 156.76 s). Only the error rate from this row is meaningful.

| | Baseline | After |
|---|---|---|
| p95 overhead at 50 / 100 / 250 VUs | 3.05 / 16.91 / timeouts | 0.05 / 0.05 / 0.16 s |
| Breaking point | **50 VUs** (p95 overhead 3.05 s) | **500 VUs** (36.19% errors); 250 VUs passed |
| Highest throughput with 0 errors | 3.70 RPS (50 VUs) | 22.97 RPS (250 VUs) |
| API CPU avg at 100 VUs (% of one core) | 11 | 26 |
| Host CPU avg at 100 VUs | 11% | 26% |
| API memory, max during stage, at 250 VUs | 369 MB | 794 MB |
| k6 CPU, max at any level (% of one core) | 3 | 4 |

Full per-level tables, with CPU, memory, CPU steal and Postgres connections: run `python loadtest/analyze.py <folder> 10.8 3m` on `loadtest/results/{baseline,after}/explain`.

## Baseline vs after: the other two endpoints

**`/explain` with an unknown card** returns 404 after the API-key check plus one new Postgres connection and query. No mocked work.

| VUs | Baseline RPS | Baseline p95 s | Baseline errors | After RPS | After p95 s | After errors |
|---|---|---|---|---|---|---|
| 10 | 120.96 | 0.12 | 0.00% | 118.42 | 0.12 | 0.00% |
| 50 | 118.13 | 0.54 | 0.00% | 119.40 | 0.53 | 0.00% |
| 100 | 120.02 | 0.97 | 0.00% | 113.36 | 0.97 | 0.00% |
| 250 | 119.49 | 2.23 | 0.00% | 110.93 | 3.88 | 0.00% |
| 500 | 117.27 | 4.43 | 0.00% | 186.22* | 5.56 | 60.29% |

- **CPU-bound in both runs:** host CPU averaged 99–100% at every level, and Postgres averaged 54–84% of a core. The fix doesn't target this path.
- **Breaking point is 250 VUs in both** (p95 2.23 s before, 3.88 s after).
- **At 500 VUs the fix made it worse.** With 512 threads, up to 500 requests open database connections at once. Postgres logged 402 `sorry, too many clients already` refusals during this stage, and k6 got 3,965 closed connections (EOF).
- \* The 186.22 RPS includes fast failures.
- The API's own logs for this stage were lost when the container was restarted for the next test, so the exact path from refused DB connection to closed HTTP connection is not confirmed.

**`/health`** returns a fixed JSON response, with no I/O.

| VUs | Baseline RPS | Baseline p95 s | After RPS | After p95 s |
|---|---|---|---|---|
| 10 | 1,238.40 | 0.01 | 1,267.64 | 0.01 |
| 100 | 1,155.58 | 0.10 | 1,185.18 | 0.10 |
| 500 | 1,139.18 | 0.52 | 1,118.80 | 0.59 |

- **No errors, and the threshold was never crossed up to 500 VUs, in either run.**
- **The API process averaged 80–94% of one core per level (max 98%).** With one uvicorn worker, Python can do this work on only about one core at a time.
- **k6 used up to 51% of a core on this test**, so it competed with the service for CPU. This is the test where running k6 on the same server matters most.
- The fix made no clear difference here.

## What was diagnosed, and how

1. **Throughput plateau.** Baseline `/explain` throughput stopped at 3.70 RPS (50 VUs) and 3.68 RPS (100 VUs). CPU stayed at 11–12% and Postgres had at most 8 connections. By Little's law, 40 requests in flight ÷ 10.8 s = 3.70 RPS, and 100 users ÷ 3.68 RPS = 27.2 s, matching the measured p50 of 27.14 s.
2. **Profile.** A py-spy dump at 100 VUs (`results/diagnosis/py-spy-dump-100vus.txt`, from a separate run that reproduced 3.67 RPS and p50 27.12 s) showed:
   - exactly **40 "AnyIO worker thread"s, all busy**: 37 in the Claude stub's sleep, 2 in the Voyage stub's sleep, 1 in a Postgres query
   - the event loop thread idle in `epoll`

   So about 60 of the 100 requests were waiting for a free thread. `explain` is a plain `def` endpoint, so Starlette runs each request in a worker thread for its whole ~11 s, and its default limit is 40 threads.
3. **Fix.** `src/api/main.py` sets the limit from `THREAD_LIMIT` at startup. The default stays 40, so production behaviour is unchanged; the "after" run used 512.
   - 512 was chosen to exceed the largest test level (500 VUs), so threads would no longer be the limit. It isn't a tuned value.
   - The default stays 40 because the daily budget check runs before a request and the spend is recorded after it. With N requests in flight, real Claude spend can overshoot `MAX_DAILY_DOLLARS` by up to N requests' cost.

### What broke next (found, not fixed)

- **Memory.** During after-explain at 500 VUs:
  - host memory used reached 1,826 of 1,834 MB, and the API container reached 1,071 MB
  - the metrics sampler then got no reading for 257 s, and my SSH connections to the server timed out
  - after the stage ended, the API stayed at 1,076 MB, so the memory was being held, not used by in-flight requests

  API memory also grew in the baseline (126 MB at 10 VUs to 488 MB at 500). The likely cause was the vector search's query cache (`src/retrieval/vector.py`), which kept every query's 1024-float vector forever. **Confirmed with tracemalloc and fixed on 2026-12-05;** see "Third fix" below.
- **Postgres connections.** `card_exists`, `card_label`, `get_prices` and `find_cards` each open a new connection. Postgres refused 90 connections during after-explain at 500 VUs and 402 during after-unknown_card at 500 VUs (`max_connections` = 100). **Fixed on 2026-12-05 with a connection pool;** see "Second fix" below.
- **No cancellation.** When k6 gives up after 60 s, the server still finishes the request on a worker thread. In the baseline this left so many queued requests that the server sent no responses from 12:52 to 12:59 UTC. That invalidated the first unknown_card run, which is kept as `results/baseline/unknown_card-contaminated/` and was re-run on a fresh container.

## Second fix: a shared Postgres connection pool (2026-12-05)

**Change:** `src/db.py` adds one `psycopg_pool` pool, holding at most 20 connections (`DB_POOL_SIZE`). `card_exists`, `card_label`, `get_prices`, `find_cards` and the vector search now borrow a connection from it instead of opening their own; the vector search used to share one connection across every thread. The ingest scripts still connect directly.

**Comparison:** the "pool" run (`results/pool/`) is the same `run_all.sh` with `THREAD_LIMIT=512`, on the same server and data, as the "after" run above. The only difference is the pool, and each configuration ran once.

**Explain with an unknown card** (auth plus one database query):

| VUs | After RPS | After p95 s | After errors | Pool RPS | Pool p95 s | Pool errors |
|---|---|---|---|---|---|---|
| 10 | 118.42 | 0.12 | 0.00% | 544.00 | 0.03 | 0.00% |
| 50 | 119.40 | 0.53 | 0.00% | 522.80 | 0.13 | 0.00% |
| 100 | 113.36 | 0.97 | 0.00% | 529.87 | 0.25 | 0.00% |
| 250 | 110.93 | 3.88 | 0.00% | 505.47 | 0.63 | 0.00% |
| 500 | 186.22* | 5.56 | 60.29% | 477.24 | 1.23 | 0.00% |

\* Includes requests that failed quickly.

- **Breaking point:** 250 VUs before; **not reached up to 500 VUs** with the pool (p95 1.23 s, 0 errors).
- **Postgres refusals ("too many clients"):** 402 during the after run, **0** during the whole pool run.
- **Postgres CPU** averaged 54–84% of a core before and 10–12% with the pool, so opening connections was what had kept Postgres busy.
- **The API process now averages 89–103% of one core**, so the next limit for this endpoint is the single uvicorn process (one core).
- **k6 used 23–28% of a core** on this test, compared with 6–9% before (33% at 500 VUs). That's because it was sending 4.5–4.7 times as many requests.

**`/explain`:**

| VUs | After p95 overhead s | Pool p95 overhead s | After host CPU avg | Pool host CPU avg | After Postgres CPU avg | Pool Postgres CPU avg |
|---|---|---|---|---|---|---|
| 100 | 0.05 | 0.03 | 26% | 8% | 20% | 3% |
| 250 | 0.16 | 0.04 | 63% | 17% | 51% | 6% |
| 500 | invalid | invalid | 92% | 32% | 72% | 10% |

- **Throughput:** at 250 VUs the pool run reached 23.12 RPS, against 22.97 after. Throughput was already set by the 10.8 s of stubbed time, so the pool mainly cut the CPU each request costs.
- **At 500 VUs it still fails:** 21.64% errors (577 timeouts, 9 closed connections), against 36.19% after.
  - Host memory reached 1,814.5 of 1,834 MB.
  - The kernel's out-of-memory killer killed the API process (uvicorn) at 06:00:39 UTC, while it was using about 1.1 GB.
  - Latencies from this stage are invalid, as in the after run. The pool doesn't address memory.

**`/health`:** 1,073–1,299 RPS, 0 errors, p95 at most 0.61 s. That's within 7.1% of the after run at every level (largest difference at 50 VUs, 7.1% higher). `/health` doesn't use the database, so no change was expected.

## Third fix: a size limit on the query cache (2026-12-05)

**Change:** `VectorSearch.query_cache` in `src/retrieval/vector.py` used to be a plain dict that kept every query's vector. It is now a least-recently-used cache of at most 500 vectors (about 17 MB), with a lock because the API searches from many threads. The evals still pre-embed their questions with `prepare()` and hit the cache. Hybrid retrieval on the 23 questions with expected documents scored the same as the recorded run (recall@1/3/5 0.48 / 0.67 / 0.74).

**Confirming the cause (tracemalloc, local):** `loadtest/mock_main.py` gained an opt-in `/debug/memory` route (`MOCK_TRACEMALLOC=1`) that lists the source lines holding the most live Python memory. The test was 100 VUs for 3 minutes with 512 threads, on Docker Desktop on Windows (not EC2):

| | Requests | Python memory traced | Held by query vectors | Container memory after the test |
|---|---|---|---|---|
| Before | 1,822 | 125.6 MB | 121.82 MB (3,738,722 blocks) | 674.8 MiB |
| After | 1,839 | 19.9 MB | 16.72 MB (513,002 blocks) | 267.1 MiB |

The vectors are created in the stubbed `fake_embed` (`mock_main.py:51`) and kept alive by the cache. In the before run that is about 67 KB per request, two vectors of 1,024 Python floats. After the fix the count stays near 500 vectors (513,002 blocks ≈ 500 × 1,026). The container figures include tracemalloc's own overhead, so they are only good for comparing the two runs.

**Soak test (EC2, 100 VUs for 20 minutes, `THREAD_LIMIT=512`, tracemalloc off; `results/soak-before/`, `results/soak-after/`):**

| | Requests | Errors | p95 s | API memory at minute 0 → 10 → 20 | Host memory max |
|---|---|---|---|---|---|
| Before (pool code) | 11,278 | 0.00% | 10.85 | 151.8 → 606.4 → 1,041.4 MB | 1,617.8 MB |
| After | 11,274 | 0.00% | 10.86 | 140.1 → 146.9 → 148.4 MB | 740.0 MB |

Before the fix, memory grew by about 45 MB per minute for the whole run, roughly 79 KB per request, with no sign of levelling off. After it, memory grew by 8.3 MB over 20 minutes, most of it in the first 2 minutes.

**Full run (`results/cache/` and `results/cache-rerun/`):** the same `run_all.sh` with `THREAD_LIMIT=512` as the pool run. In the first run the metrics sampler crashed after the 100-VU stage: `docker stats` showed `--` for a k6 container that was shutting down. The sampler now skips such rows, and explain at 250 and 500 VUs was re-run on a fresh container to get server metrics. Both runs are shown here.

| `/explain` VUs | Pool RPS | Pool p95 s | Pool errors | Pool API mem max | Cache RPS | Cache p95 s | Cache errors | Cache API mem max |
|---|---|---|---|---|---|---|---|---|
| 100 | 9.27 | 10.83 | 0.00% | 393 MB | 9.27 | 10.83 | 0.00% | 143 MB |
| 250 | 23.12 | 10.84 | 0.00% | 790 MB | 23.14 / 23.14 | 10.83 / 10.83 | 0.00% / 0.00% | n/a / 172 MB |
| 500 | 16.41 | invalid (OOM) | 21.64% | 1,128 MB | 45.79 / 45.93 | 11.07 / 11.07 | 0.00% / 0.00% | n/a / 221 MB |

(Cache columns with two values show first run / re-run.)

- **Breaking point:** `/explain` now stays under the threshold at every level up to 500 VUs, with a p95 overhead of 0.27 s at 500. Before this fix it failed at 500.
- **At 500 VUs (re-run):** host memory peaked at 982.5 of 1,834 MB, host CPU averaged 32%, the API process averaged 44% of a core, and Postgres had at most 26 connections. The kernel logged no new out-of-memory kills, and Postgres logged no "too many clients" refusals.
- **Throughput at 500 VUs** is 45.93 RPS, about 500 / 10.89 s. So the service now keeps up with the stubbed model time, and the next limit is beyond 500 users on this box.
- **unknown_card and `/health`:** 479.98–548.82 RPS and 1,072.98–1,292.62 RPS, 0 errors at every level. Both are in line with the pool run; neither path uses the cache.

## Caveats

- **The LLM and embeddings are stubs.** These numbers measure this service's own capacity around fixed 10.8 s calls. Real throughput would also be limited by Anthropic's rate limits and the real latency spread, and by cost: at the measured $0.050 per agent answer, 22.97 RPS would spend about $1.15 per second.
- **One run per configuration**, apart from explain at 250 and 500 VUs in the cache run, which ran twice (the throughput figures agree within 0.3%).
- **The soak test was 20 minutes at 100 VUs**, not hours. It shows that the cache's growth is gone, not that there's no slower leak elsewhere.
- **k6 ran on the same 2-vCPU server.** It used at most 4% of a core on `/explain` but up to 51% on `/health`.
- **Burst-credit throttling:** CPU steal was ≤ 0.5% throughout, so no throttling was seen. CloudWatch credit balance was not checked (no AWS CLI credentials).
- **Run order differed slightly:**
  - Baseline explain and health ran in one sequence without restarts. The re-run of baseline unknown_card started on a fresh container.
  - The after run restarted the API before each endpoint (`run_all.sh`).
  - So baseline health ran with more retained memory than after health (576–579 MB vs 100–125 MB). Its throughput differed by at most 4.5% at any level.
- **The steady window starts 15 s after the ramp ends**, measured from when `run_stages.sh` launched k6, so the first sample or two may be slightly early.

## Reproduce

On your machine, from the project root, copy the code to the server, then SSH in:

```powershell
git archive -o deploy.tar HEAD
```

```powershell
scp -i C:\Users\aaron\.ssh\RSA.pem deploy.tar ubuntu@SERVER_IP:~
```

On the server:

```bash
tar -xf ~/deploy.tar -C ~/app && rm ~/deploy.tar && cd ~/app
docker compose -f docker-compose.yml -f loadtest/docker-compose.loadtest.yml up -d --build db api-loadtest
docker pull grafana/k6:1.0.0
```

Baseline (40 threads) and after (512 threads), each taking about 55 minutes:

```bash
THREAD_LIMIT=40 nohup loadtest/run_all.sh baseline > loadtest/baseline.log 2>&1 &
```

```bash
THREAD_LIMIT=512 nohup loadtest/run_all.sh after > loadtest/after.log 2>&1 &
```

Tables (anywhere with Python 3; `-` means no mocked time):

```bash
python3 loadtest/analyze.py loadtest/results/after/explain 10.8 3m
python3 loadtest/analyze.py loadtest/results/after/unknown_card - 1m
python3 loadtest/analyze.py loadtest/results/after/health - 1m
```

Soak test (20 minutes at 100 VUs) and memory profile:

```bash
THREAD_LIMIT=512 docker compose -f docker-compose.yml -f loadtest/docker-compose.loadtest.yml up -d api-loadtest
loadtest/run_stages.sh soak explain 20m "100"
THREAD_LIMIT=512 MOCK_TRACEMALLOC=1 docker compose -f docker-compose.yml -f loadtest/docker-compose.loadtest.yml up -d api-loadtest
curl -s localhost:8002/debug/memory
```

Profile (needs the `SYS_PTRACE` capability, which the compose file adds):

```bash
docker exec app-api-loadtest-1 pip install py-spy
docker exec app-api-loadtest-1 py-spy dump --pid 1
```

Stop the test containers afterwards:

```bash
docker compose -f docker-compose.yml -f loadtest/docker-compose.loadtest.yml stop api-loadtest db
```

The baseline in this file was run with `run_stages.sh` called directly (explain, then unknown_card, then health). That sequence is in `results/baseline/baseline.log`. `run_all.sh` was written after the unknown_card contamination, so a fresh `run_all.sh baseline` restarts between endpoints and is the cleaner way to repeat it.

## Resume bullets

Each uses only numbers measured above. Say the LLM was stubbed if asked.

- Load-tested a FastAPI + Postgres/pgvector RAG agent service on AWS EC2 with k6, stubbing the LLM and embedding APIs with latencies taken from production traces; found throughput capped at 3.70 req/s with CPU at ~11%, and used py-spy to trace it to a 40-thread worker pool.
- Raised the API's worker-thread limit, cutting p95 latency at 100 concurrent users from 27.71 s to 10.85 s (against 10.8 s of stubbed model time) and raising throughput from 3.70 to 22.97 req/s with 0 errors at 250 users.
- Moved the service's breaking point (p95 overhead > 2 s or > 1% errors) from 50 to 500 concurrent users on a 2-vCPU t4g.small, and identified the next limits from server metrics and logs: memory exhaustion (API at 1,071 MB on a 1.8 GB host) and per-request Postgres connections exceeding `max_connections` (402 refusals).
- Replaced per-query Postgres connections with a shared 20-connection pool, cutting connection refusals from 402 to 0. On a lookup endpoint, it raised throughput from 118.42 to 544.00 req/s and cut p95 at 500 concurrent users from 5.56 s with 60.29% errors to 1.23 s with 0 errors.
- Traced an out-of-memory crash at 500 concurrent users to an unbounded embedding cache using tracemalloc (121.8 MB after 1,822 requests) and replaced it with a 500-entry LRU cache. In a 20-minute soak, API memory growth fell from 889.6 MB to 8.3 MB. The service then handled 500 concurrent users with 0 errors at 45.93 req/s, up from 21.64% errors, with p95 latency of 11.07 s against 10.8 s of stubbed model time.
