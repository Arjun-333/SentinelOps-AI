# SentinelOps AI — Detailed Project Report (DPR)

> **Purpose of this document:** Read this once from top to bottom and you will understand every layer of SentinelOps AI v3.0 — what problem it solves, how data flows through every file, why each engineering decision was made, what is real vs. simulated, and how to defend it in a technical interview.

---

## 1. What Problem Does SentinelOps AI Solve?

When a backend service goes down in production (e.g., exhausted DB connection pool, HTTP 500 spike, OOMKilled container, bad deploy), an on-call Site Reliability Engineer (SRE) normally wastes 10–30 minutes doing repetitive triage:
1. Checking if the alert is a duplicate of one already being worked on.
2. Pulling metrics from Prometheus, checking `/health`, tailing container logs, and checking recent `git` commits.
3. Searching internal runbooks and old postmortems to recognize the failure pattern.
4. Deciding on a safe fix, running it, verifying metrics actually recovered, and writing a postmortem.

**SentinelOps AI automates steps 1–3 and proposes step 4 — while keeping a human in the loop (HITL) before anything mutates infrastructure.**

Core design principle:
> **Separate read-only investigation from write actions.** An LLM can freely call safe read-only diagnostic tools, but it can **never** run arbitrary shell commands and can **never** execute a remediation without passing a durable operator approval gate (`interrupt_before=["execute"]`) and an explicit allowlist.

---

## 2. End-to-End Lifecycle of a Real Incident

Here is exactly what happens from the moment a fault occurs to the moment the incident is closed:

```mermaid
sequenceDiagram
    participant Op as Engineer / Traffic
    participant DS as demo-service (:8090)
    participant Prom as Prometheus (:9090)
    participant AM as Alertmanager (:9093)
    participant API as FastAPI (:8001)
    participant DB as SQLite DB
    participant LG as LangGraph Swarm
    participant LLM as Gemini 2.5 Flash

    Op->>DS: POST /fault/db-leak (holds Postgres pool conns)
    Prom->>DS: GET /metrics (scrapes db_pool_in_use / max >= 0.85)
    Prom->>AM: Fires DemoServiceDbPoolExhausted
    AM->>API: POST /api/webhooks/alertmanager
    API->>DB: ingest_incident() — deduplicates by SHA-256 fingerprint
    Op->>API: POST /api/incidents/active/{id}/investigate
    API->>LG: ainvoke(initial_state, thread_id)
    LG->>LLM: detection_node (Pydantic DetectionOutput)
    LG->>LLM: investigate_node (binds 7 read-only tools, max 3 rounds)
    LG->>API: executes Prometheus / health / docker / git / RAG tools
    LG->>LLM: rca_node (Pydantic RCAOutput + confidence)
    opt confidence < 0.8 (max 1 pass)
        LG->>DB: retrieval_node (Hybrid BM25 + Dense RRF)
        LG->>LLM: rca_node (refines RCA with runbooks)
    end
    LG->>LLM: resolution_node (postmortem + allowlisted RemediationAction)
    LG->>DB: Saves checkpoint BEFORE execute_node & pauses
    API-->>Op: status = awaiting_approval + proposed_action + postmortem
    Op->>API: POST /api/incidents/active/{id}/approve
    API->>DB: Appends immutable row to incident_approvals
    API->>LG: aupdate_state() + ainvoke(None, thread_id)
    LG->>DS: execute_node -> POST /fault/reset (or docker restart)
    LG->>DS: verify_node -> polls /health & Prometheus SLOs
    LG->>DB: status = resolved (or failed) + auto-indexes postmortem into RAG
```

---

## 3. Deep Dive: Every Backend Subsystem

### 3.1 Configuration & Cost Accounting (`backend/app/config.py`)
Centralizes all runtime settings via environment variables (loaded from `backend/.env`):
- **LLM & Embeddings:** `LLM_PROVIDER` (`auto|gemini|openai|none`), `GEMINI_MODEL` (default `gemini-2.5-flash`), `GEMINI_EMBEDDING_MODEL` (default `models/gemini-embedding-001`), `OPENAI_MODEL` (`gpt-4o-mini`), `LLM_TIMEOUT_SECONDS` (`25`).
- **Explicit Pricing Table (`MODEL_PRICING_PER_1M`):** Stores `(input_usd, output_usd)` per 1M tokens so cost estimates are transparent and auditable instead of opaque magic numbers.
- **Security:** `SENTINELOPS_API_KEY`, `SENTINELOPS_REQUIRE_AUTH`, `ALERTMANAGER_WEBHOOK_SECRET`.
- **Observability & Allowlist:** `PROMETHEUS_URL`, `DEMO_SERVICE_URL`, `DEMO_REPO_PATH`, `ALLOWLISTED_DOCKER_CONTAINERS` (default `sentinelops-demo-service`).
- **SLO Verification Thresholds:** `SLO_MAX_LATENCY_MS` (`500.0`), `SLO_MAX_ERROR_RATE` (`5.0%`), `SLO_MAX_DB_POOL_UTIL` (`0.85`), `VERIFY_RETRIES` (`5`), `VERIFY_INTERVAL_SECONDS` (`2.0`).

### 3.2 Authentication & Webhook Security (`backend/app/auth.py`)
- **`require_operator`:** FastAPI dependency protecting mutating endpoints (`create/delete` runbooks, custom incidents, postmortems, `investigate`, `approve`, `reject`).
  - When `SENTINELOPS_API_KEY` is unset (and `REQUIRE_AUTH=false`), runs in `local-dev` mode for frictionless local testing.
  - When enabled, missing header → `401 Unauthorized`, wrong header → `403 Forbidden`, using **`secrets.compare_digest()`** to prevent timing attacks.
- **`verify_webhook_secret`:** Protects `POST /api/webhooks/alertmanager` with `X-Webhook-Secret` when configured.

### 3.3 Async Structured LLM Layer (`backend/app/agents/llm.py` & `schemas.py`)
**Why this matters:** Early versions used synchronous `llm.invoke()` inside `async def` FastAPI routes (blocking the entire event loop while waiting on HTTP calls to the LLM) and extracted JSON with fragile regexes.

Current implementation:
- `get_llm_client()` uses **`ChatGoogleGenerativeAI`** (fixed from the broken `ChatGoogleGenAI` import) or `ChatOpenAI`.
- `ainvoke_structured(node_name, schema, prompt)` wraps `llm.with_structured_output(schema, include_raw=True)` and calls **`await structured.ainvoke(prompt)`**.
- **Schemas (`backend/app/agents/schemas.py`):**
  - `DetectionOutput` (`service`, `severity`, `trigger_reason`, `classification`, `thoughts`)
  - `RCAOutput` (`confidence`, `probable_cause`, `affected_files`, `triggering_commit`, `technical_details`, `citations`, `search_query`, `thoughts`)
  - `RemediationAction` (`action_type: Literal["reset_demo_fault", "restart_container", "manual_review"]`, `target`, `rationale`, `expected_outcome`, `rollback_plan`)
  - `ResolutionOutput` (`remediation_plan`, `postmortem_report`, `proposed_action`, `ssh_commands`)
- **Real Telemetry:** Captures wall-clock `latency_ms` via `time.perf_counter()`, extracts `input_tokens`/`output_tokens` from `raw_msg.usage_metadata`, computes `est_cost_usd`, and logs errors cleanly if parsing/API calls fail — degrading to deterministic fallback without crashing.

### 3.4 Read-Only Diagnostic Tools (`backend/app/agents/tools.py`)
The `investigate_node` binds 7 read-only LangChain `@tool` functions (up to 3 autonomous tool rounds):

| Tool | What It Calls | Safety Guardrail |
| :--- | :--- | :--- |
| `query_prometheus(promql)` | `GET {PROMETHEUS_URL}/api/v1/query` | Read-only query API, 5s timeout |
| `check_demo_health()` | `GET {DEMO_SERVICE_URL}/health` | Read-only GET, 4s timeout |
| `query_container_logs(container_name, tail)` | `docker logs --tail N <container>` | Allowlist check, `tail` capped 5–100, list args (no `shell=True`) |
| `inspect_container(container_name)` | `docker inspect --format ... <container>` | Allowlist check, list args (no `shell=True`) |
| `get_recent_git_commits(limit)` | `git log -n N` on `DEMO_REPO_PATH` | `limit` capped 1–15, list args |
| `get_commit_diff(commit_sha)` | `git show --stat <sha>` | Strict regex `^[0-9a-fA-F]{4,40}$` prevents flag/shell injection |
| `search_runbooks(query, k)` | Local Hybrid BM25 + Dense RRF retriever | `k` capped 1–5 |

Every tool call is appended to `tool_calls` with `{tool, args, ok, latency_ms, summary/error}` so the RCA agent and human operator can see **exactly** what evidence was collected (including honest failures when a target service is unreachable).

### 3.5 Durable State, Multi-Incident Queue & SQLite Schema (`backend/app/db.py`)
SQLite runs in **WAL mode** with foreign keys enabled and thread-safe `RLock` locking. There are **10 tables**:

| Table | Purpose |
| :--- | :--- |
| `incidents` | Multi-incident queue with `fingerprint`, `source`, `status` lifecycle, `alert_count`, JSON columns for metrics/logs/RCA/tool calls/telemetry/execution/verification, `thread_id`, `postmortem_id`. |
| `incident_approvals` | Immutable audit log of every `approved`/`rejected` decision (`operator`, `comment`, `dry_run`, `action_json`, timestamp). |
| `agent_runs` | Per-node telemetry across all runs (`node_name`, `mode`, `model`, `latency_ms`, `input_tokens`, `output_tokens`, `est_cost_usd`, `status`, `error`). |
| `lg_checkpoints` | Durable serialized LangGraph state snapshots keyed by `(thread_id, checkpoint_ns, checkpoint_id)`. |
| `lg_writes` | Pending channel writes tied to LangGraph checkpoints. |
| `runbooks` | Seeded + user-created + auto-indexed postmortem knowledge base documents. |
| `runbook_embeddings` | Cached dense embedding vectors keyed by `(runbook_id, model)` with SHA-256 `content_hash` invalidation (FK `ON DELETE CASCADE`). |
| `postmortems` | Generated Markdown postmortems and metadata for audit history. |
| `custom_incidents` | Persisted custom scenarios for the UI simulator deck. |
| `incident_events` | Chronological event stream of triggers, deduplications, pauses, approvals, and resolutions. |

**Fingerprint Deduplication:**
`make_fingerprint(service, title, labels)` hashes `service|alertname`. If a matching incident is already non-terminal (anything except `resolved` or `rejected`), `ingest_incident()` **increments `alert_count`** instead of paging the team with duplicate incidents.

### 3.6 Durable LangGraph Checkpointer (`backend/app/agents/checkpointer.py`)
Implements `SQLiteCheckpointSaver(BaseCheckpointSaver)` using LangGraph's built-in `self.serde.dumps_typed` / `loads_typed`.

**Why `interrupt_before=["execute"]` instead of calling `interrupt()` inside a node?**
In Python 3.10, LangGraph's `get_config()` raises `RuntimeError` when called inside an `async` context (`interrupt()` requires Python 3.11+ task context propagation). Using `workflow.compile(checkpointer=..., interrupt_before=["execute"])` works identically on **Python 3.10, 3.11, 3.12, and 3.13**:
1. `start_incident_investigation()` runs `detection → investigate → rca ⇄ retrieval → resolution` and stops cleanly before `execute`, persisting the checkpoint to `lg_checkpoints`.
2. `resume_incident_approval(..., decision="approved")` updates state via `aupdate_state()` and calls `ainvoke(None, config=config)` to execute `execute → verify → END`.
3. `resume_incident_approval(..., decision="rejected")` closes out the checkpoint via `aupdate_state(..., as_node="verify")` without ever running `execute`.

### 3.7 Allowlisted Remediation Executor & SLO Verifier (`backend/app/executor.py`)
- **Strict Allowlist:** Only three `action_type` values exist:
  1. `reset_demo_fault` → `POST {DEMO_SERVICE_URL}/fault/reset`
  2. `restart_container` → `docker restart <target>` **only** if `<target>` is in `ALLOWLISTED_DOCKER_CONTAINERS`
  3. `manual_review` → no-op, escalates to human SRE
- **Dry-Run Support:** Setting `"dry_run": true` validates the action path and records the approval audit log without mutating infrastructure.
- **Post-Action SLO Verification (`verify_slo_recovery`):** Never trusts exit code `0` alone and avoids false failures from Prometheus's trailing 1-minute error-rate window. Requires **2 consecutive passing checks** covering:
  - HTTP `/health` returns `200 OK`, `active_fault == "none"`, `db_pool_utilization <= SLO_MAX_DB_POOL_UTIL`, latency ≤ `SLO_MAX_LATENCY_MS`
  - Live synthetic probe `GET /api/pay` returns `200 OK` within `SLO_MAX_LATENCY_MS`
  - Prometheus live gauges (when reachable): `up == 1` and `db_pool_in_use / max <= SLO_MAX_DB_POOL_UTIL`
  - Prometheus monotonic 5xx counter delta: **`new_5xx_delta == 0.0`** between consecutive checks (while still logging `trailing_1m_error_rate_pct` for operator visibility)
  - Only if all pass consecutively does the incident become **`resolved`**; otherwise it becomes **`failed`**.

### 3.8 Hybrid RAG Engine & Evaluation Harness (`backend/app/rag/hybrid.py` & `backend/evals/`)
Combines lexical precision with semantic recall:
1. **TF-IDF (`LocalVectorStore`):** Baseline cosine similarity (kept for ablation comparison and offline compatibility).
2. **Okapi BM25 (`Bm25Retriever`, `k1=1.5, b=0.75`):** Excels on exact error codes, identifiers, and flags (`ExitCode 137`, `NXDOMAIN`, `40P01`, `KeyError`). Compound tokens are split (`exitcode-137` → `exitcode-137`, `exitcode`, `137`).
3. **Dense Semantic Retrieval (`DenseRetriever`):** Uses `GoogleGenerativeAIEmbeddings(model="models/gemini-embedding-001")` (3,072 dims) or OpenAI embeddings. Vectors are **cached in SQLite `runbook_embeddings`** using a SHA-256 content hash so unchanged docs are never re-embedded.
4. **Reciprocal Rank Fusion (RRF):** Combines ranked lists without needing to normalize incompatible raw scores:
   $$\text{RRF}(d) = \sum_{r} \frac{1}{60 + \text{rank}_r(d)}$$
   Falls back gracefully to `bm25 + tfidf` RRF when no embedding API key is configured.
5. **Continuous Feedback Loop:** When a live incident passes SLO verification (`recovered = true`), `index_resolved_postmortem()` writes the root cause and verified fix back into the `runbooks` table (`POSTMORTEM_<pm_id>`), so future incidents benefit from past fixes.

**Measured Retrieval Ablation (`backend/evals/report.md`, 15 runbooks, 28 labeled queries):**

| Retriever | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `tfidf` | 92.9% | 100.0% | 100.0% | 0.964 | 3.73ms |
| `bm25` | 92.9% | 100.0% | 100.0% | 0.964 | 2.73ms |
| `dense` (`gemini-embedding-001`) | **100.0%** | 100.0% | 100.0% | **1.000** | 919.76ms |
| `hybrid` (`bm25 + dense RRF`) | **100.0%** | 100.0% | 100.0% | **1.000** | 769.54ms |

*Honest trade-off note:* BM25/TF-IDF run in ~3ms locally, whereas API-backed dense embeddings take ~770ms–920ms (mostly query embedding latency). On a 15-doc starter corpus, lexical methods are already strong; expanding to 100+ messy real-world postmortems is where hybrid dense+BM25 shines most.

### 3.9 Real Observability Lab (`lab/` + `docker-compose.yml`)
Provides real infrastructure to trigger, observe, diagnose, and heal — mapped to **non-conflicting host ports**:

| Service | Host Port | Role |
| :--- | :--- | :--- |
| `demo-service` | `8090` | FastAPI microservice with a real `psycopg2` `ThreadedConnectionPool(maxconn=8)`, Prometheus `/metrics`, and fault endpoints (`/fault/db-leak`, `/fault/error-storm`, `/fault/latency`, `/fault/memory-leak`, `/fault/reset`). |
| `lab-postgres` | `5433` | Real PostgreSQL 15 instance backing `demo-service`. |
| `prometheus` | `9090` | Scrapes `demo-service:8090/metrics` every 5s and evaluates 4 PromQL alert rules (`DemoServiceDbPoolExhausted`, `DemoServiceHighErrorRate`, `DemoServiceHighLatency`, `DemoServiceDown`). |
| `alertmanager` | `9093` | Groups firing/resolved alerts and POSTs webhooks to `http://backend:8000/api/webhooks/alertmanager`. |
| `backend` | `8001` | SentinelOps AI FastAPI server. |
| `frontend` | `8080` | Nginx-served React production bundle proxying `/api` & `/assistant` to `backend`. |
| `traffic-gen` | — | Continuous `curl` loop hitting `/api/pay` every 1s so Prometheus rate/histogram alerts fire realistically. |

---

## 4. Complete API Reference

### Production / v3 Endpoints
| Method & Path | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /api/health` | Public | Reports DB counts, LLM & embedding model status, auth mode, lab URLs. |
| `POST /api/webhooks/alertmanager` | `X-Webhook-Secret` (if set) | Ingests firing/resolved Alertmanager alerts with fingerprint deduplication. |
| `GET /api/incidents/active` | Public | Lists multi-incident queue (supports `?status=...&limit=...`). |
| `POST /api/incidents/active` | `X-API-Key` (if set) | Manually logs an incident into the queue. |
| `GET /api/incidents/active/{id}` | Public | Full incident detail: tool calls, node telemetry, approvals, execution, verification. |
| `POST /api/incidents/active/{id}/investigate` | `X-API-Key` (if set) | Runs async LangGraph investigation and pauses at `awaiting_approval`. |
| `POST /api/incidents/active/{id}/approve` | `X-API-Key` (if set) | Resumes checkpointed graph, runs allowlisted executor (`dry_run` optional), verifies SLO recovery. |
| `POST /api/incidents/active/{id}/reject` | `X-API-Key` (if set) | Logs rejection, closes checkpoint without executing. |
| `GET /api/runs/metrics` | Public | Aggregated real node latency, token counts, cost USD, grouped by node & model. |
| `GET /api/executor/allowlist` | Public | Returns allowed actions, Docker containers, and SLO thresholds. |
| `POST /api/rag/search` | Public | Searches runbooks with `mode`: `"hybrid"`, `"bm25"`, `"tfidf"`, or `"dense"`. |

### Runbooks, Postmortems, Events & Legacy Simulator Endpoints
- `GET / POST /api/runbooks`, `DELETE /api/runbooks/{id}`
- `GET /api/postmortems`, `GET / DELETE /api/postmortems/{id}`
- `GET /api/events`
- `GET / POST /api/incidents`, `DELETE /api/incidents/{id}` (simulator scenario templates)
- `GET /api/simulator/status`, `POST /api/simulator/trigger`, `POST /api/simulator/resolve`
- `GET /api/swarm/analyze` (SSE stream for the dashboard)
- `POST /assistant/interpret`, `POST /assistant/query` (async voice/command uplink)

---

## 5. Frontend Overview (`frontend/src/`)

A React 19 + TypeScript + Tailwind CSS dashboard (single Cyber Obsidian theme with red `threat-alert` mode during outages):
- **`TelemetryPanel.tsx`:** Outage control deck (select/register/delete simulator faults) + live sparklines per service.
- **`SwarmCommsPanel.tsx`:** Interactive SVG agent network (`swarm-agent-network.tsx`) + live SSE comms feed.
- **`LogsAndPostmortemPanel.tsx`:** Alert banner, live logs, Markdown postmortem renderer (`MarkdownRenderer.tsx`), audit history, and display-only SSH command playback.
- **`RunbooksPanel.tsx`:** CRUD manager + live RAG search console.
- **`VoiceAssistantCard.tsx`:** Manual command input + optional browser Web Speech API / clap wake-word hook wired to `/assistant/*`.

---

## 6. Recorded Live Verification Snapshots

### A. Full 7-Container Compose End-to-End Run (`INC-DFC77195`, `dry_run: false` → `resolved`)
1. Started all 7 services (`backend`, `frontend`, `lab-postgres`, `demo-service`, `prometheus`, `alertmanager`, `traffic-gen`).
2. Injected real PostgreSQL pool leak via `POST http://localhost:8090/fault/db-leak` → `8/8` connections held.
3. **Prometheus → Alertmanager automatically delivered the webhook** into the containerized backend (`INC-DFC77195`, fingerprint `14963bf8c267c474` — zero manual webhook call).
4. Autonomous `gemini-2.5-flash` investigation paused at `awaiting_approval` (`PM-49AA7C1D`), proposing `reset_demo_fault` on `sentinelops-demo-service`:
   - `detection`: `1,469ms` · `153/113` tok · `$0.000328`
   - `investigate`: `6,309ms` · `3,059/285` tok · `$0.001630`
   - `rca`: `1,503ms` · `760/232` tok · `$0.000808`
   - `resolution`: `2,282ms` · `293/427` tok · `$0.001155`
   - **Total:** `4,265` input / `1,057` output tokens (`$0.003922` equiv. paid cost; \$0 on free tier).
5. **Live Approval (`dry_run: false`):** Executed real `POST http://demo-service:8090/fault/reset` (`12.51ms`, HTTP 200) → **`released_connections: 8`**.
6. **SLO Recovery Verifier (`recovered: true` → `status: resolved`):**
   - Attempt 1: `pay_probe=200`, `db_pool_util=0.0`, `prom_pool_util=1.0` (stale scrape) → `passed: false`
   - Attempt 2: `prom_pool_util=0.0`, `new_5xx_delta=4.0` (final pre-fix 503s scraped) → `passed: false`
   - Attempt 3: `prom_pool_util=0.0`, `new_5xx_delta=0.0`, `pay_probe=200` (`trailing_1m=58.0%`) → `consecutive_passes: 1`
   - Attempt 4: `prom_pool_util=0.0`, `new_5xx_delta=0.0`, `pay_probe=200` (`trailing_1m=55.77%`) → **`consecutive_passes: 2`, `status: resolved`**!
7. **Post-run fix:** `INC-DFC77195` caught that Debian 13 (`python:3.11-slim`) splits the `docker` CLI binary out of `docker.io` into **`docker-cli`**. Rebuilt `backend/Dockerfile` with `docker-cli` and verified both `exec_inspect_container` and `exec_query_container_logs` succeed inside the container.

### B. Earlier Pre-Fix Verification (`INC-B297604E` & `INC-2F65B1FC`)
- `INC-B297604E` (local backend + Docker lab): first exposed the trailing `rate(...[1m])` window false failure (`95.24% → 70.59%`), motivating the counter-delta + synthetic-probe verifier upgrade.
- `INC-2F65B1FC` (dry-run without lab): confirmed tools honestly report unreachable targets and auto-index resolved postmortems into `runbooks`.

- **Automated Tests:** `12/12` backend tests passing (including trailing-1m recovery & ongoing-5xx failure tests) + green CI workflow (`.github/workflows/ci.yml`).
- **Frontend:** **`LIVE HITL OPS`** tab (`frontend/src/components/LiveOpsPanel.tsx`) served on both `:5173` (dev) and `:8080` (Nginx Docker production build).

---

## 7. Known Limitations & Next Improvements

1. **Alertmanager auto-resolution webhook:** Resolved webhooks close incidents by matching fingerprint (`resolve_by_fingerprint`); note that Prometheus/Alertmanager's `resolve_timeout` is separate from our immediate post-fix `verify_slo_recovery()` check.
2. **SQLite single-node concurrency:** Ideal for local/single-worker deployments; multi-replica production would swap SQLite for **PostgreSQL + `pgvector`** and `AsyncPostgresSaver`.
3. **Kubernetes vs. Docker:** The real lab runs on **Docker Compose** (no live Kubernetes cluster or `kubectl` executor — K8s appears only in runbook text and legacy simulator presets).
4. **Corpus scale for evals:** 15 runbooks / 28 queries is a clean baseline — expanding to 100+ messy real-world postmortems would better stress the difference between lexical BM25 and dense/hybrid retrieval.
5. **Pre-existing ESLint cleanup:** TypeScript and production Vite build pass cleanly; ESLint still flags legacy warnings/errors in older UI files.

---

## 8. Interview Defense Cheat Sheet

| Likely Question | Grounded Answer |
| :--- | :--- |
| **"How do you stop the LLM from breaking production?"** | Three layers: (1) read-only diagnostic tools have no write capability and use `create_subprocess_exec` with allowlists/SHA regex (no `shell=True`); (2) the LangGraph graph pauses via `interrupt_before=["execute"]` backed by SQLite checkpoints until an authenticated operator approves; (3) the executor only accepts a Pydantic `Literal` allowlist of 3 actions and runs post-action SLO verification before closing. |
| **"Why async `ainvoke()` instead of `invoke()`?"** | FastAPI runs on a single asyncio event loop. Calling sync `invoke()` inside an `async` SSE handler stalls all other requests (health checks, polling, webhooks) for the full 2–6s LLM round-trip. |
| **"Why hybrid BM25 + dense instead of just embeddings?"** | Dense embeddings handle paraphrases (*"RAM keeps climbing until K8s kills it"* → OOM runbook), while BM25 handles exact error strings (`ExitCode 137`, `40P01`, `NXDOMAIN`) without semantic drift. RRF merges rankings without needing fragile score scaling. |
| **"Why `interrupt_before` instead of `interrupt()`?"** | On Python 3.10, `langgraph`'s `get_config()` explicitly forbids `interrupt()` inside async tasks. `interrupt_before=["execute"]` is clean, durable in SQLite, and works across Python 3.10 through 3.13. |
| **"How do you handle alert storms?"** | `ingest_incident()` computes a SHA-256 fingerprint of `service|alertname` and deduplicates repeat firing alerts onto the existing non-terminal incident row, incrementing `alert_count`. |
| **"What happens if the LLM API goes down?"** | `ainvoke_structured()` catches timeouts/parse errors, records `status="error"` and real latency in `agent_runs`, and falls back deterministically so the pipeline still degrades cleanly instead of returning HTTP 500. |
| **"How do you know your RAG actually works?"** | `backend/evals/run_eval.py` benchmarks TF-IDF, BM25, dense, and hybrid RRF on 28 labeled exact-code and paraphrase queries, writes `report.md`, and gates CI on `Recall@3 >= 0.70`. |

---

*Developed by **Arjun R**.*
