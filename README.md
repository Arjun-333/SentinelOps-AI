# SentinelOps AI — Autonomous SRE Incident Response Backend & Command Center

SentinelOps AI is an **AI-assisted Site Reliability Engineering (SRE) incident response system** built with **FastAPI**, **LangGraph**, **SQLite**, **Gemini (`gemini-2.5-flash` + `gemini-embedding-001`)**, **Prometheus + Alertmanager**, and **React + TypeScript**.

When a production service breaks (for example, a PostgreSQL connection pool leak or an HTTP 500 error storm), SentinelOps AI:
1. **Ingests the alert** (real Alertmanager webhook or simulator) and **deduplicates** repeat alerts by fingerprint into a persistent multi-incident queue.
2. **Investigates autonomously** using an **async LangGraph state machine** with **Pydantic structured outputs** and **read-only diagnostic tools** (Prometheus PromQL, service health, allowlisted Docker logs/inspect, git commit history, and hybrid RAG runbooks).
3. **Proposes a safe, allowlisted fix** and **pauses durably in SQLite** (`interrupt_before=["execute"]`) until a human operator approves or rejects it.
4. **Executes only allowlisted actions** (or `dry_run`), **verifies real SLO recovery**, records an immutable audit trail + real token/latency/cost telemetry, and **auto-indexes the resolved postmortem** back into the runbook knowledge base.

---

## Real vs. Simulated (Honest Scope)

| Component | Status | How It Actually Works |
| :--- | :--- | :--- |
| **LLM reasoning & structured outputs** | **Real** | Async `ChatGoogleGenerativeAI` (`gemini-2.5-flash`) / OpenAI with Pydantic `with_structured_output()` and graceful deterministic fallback when `LLM_PROVIDER=none` or an API call fails. |
| **Per-node telemetry (latency, tokens, cost)** | **Real** | Wall-clock `perf_counter()` + real `usage_metadata` persisted in SQLite `agent_runs` (`GET /api/runs/metrics`). |
| **Multi-incident queue & deduplication** | **Real** | SQLite `incidents` table with SHA-256 fingerprint deduplication and explicit state machine lifecycle. |
| **Durable HITL pause/resume** | **Real** | Custom `SQLiteCheckpointSaver` persists LangGraph state across restarts and pauses at `interrupt_before=["execute"]`. |
| **Diagnostic tools** | **Real** | Read-only calls to Prometheus HTTP API, `demo-service` `/health`, allowlisted `docker logs`/`inspect`, and SHA-validated `git log`/`git show` (no `shell=True`). |
| **Hybrid RAG & evaluation harness** | **Real** | Cached Okapi BM25 + TF-IDF + SQLite-cached dense embeddings (`models/gemini-embedding-001`) fused via Reciprocal Rank Fusion (RRF), benchmarked across 28 labeled queries. |
| **Allowlisted remediation & SLO verifier** | **Real** | Executes only `reset_demo_fault`, `restart_container` (allowlisted containers only), or `manual_review`, then polls health/Prometheus before marking `resolved`. |
| **Target lab (`lab/`)** | **Real** | FastAPI + real PostgreSQL `ThreadedConnectionPool` + Prometheus `/metrics` + Alertmanager webhooks in `docker-compose.yml`. |
| **Real HITL Ops UI (`LIVE HITL OPS` tab)** | **Real** | Shows live multi-incident queue, tool-call evidence, real per-node tokens/latency/cost, proposed allowlisted action, Approve (dry-run/live) & Reject controls, SLO verification, and approval audit log. |
| **Built-in Simulator Deck (Overview tab)** | **Simulated** | In-memory `SimulatorEngine` lets you click through 5 preset outage scenarios without running Docker. The SSH terminal playback in the UI is display-only illustrative commands. |

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Lab["Observability Lab (Docker Compose)"]
        DS["demo-service\n(FastAPI + Postgres :8090)"]
        PG["lab-postgres\n(:5433)"]
        PROM["Prometheus\n(:9090)"]
        AM["Alertmanager\n(:9093)"]
        DS --> PG
        PROM -->|"scrapes /metrics"| DS
        PROM -->|"fires alert rules"| AM
    end

    subgraph Backend["SentinelOps Backend (FastAPI :8001)"]
        WH["POST /api/webhooks/alertmanager"]
        DB[("SQLite\n(incidents, checkpoints,\nrunbooks, embeddings,\nagent_runs, approvals)")]
        LG["Async LangGraph Swarm\n(detect -> investigate -> rca <-> rag\n-> resolve -> PAUSE -> execute -> verify)"]
        RAG["Hybrid RAG\n(BM25 + Dense RRF)"]
        EXEC["Allowlisted Executor\n+ SLO Verifier"]
        AM -->|"webhook"| WH
        WH --> DB
        LG <--> DB
        LG <--> RAG
        LG --> EXEC
    end

    UI["React + Vite Dashboard\n(:5173 dev / :8080 Docker)"]
    UI <-->|"REST + SSE"| Backend
    EXEC -->|"reset fault / restart"| DS
```

### LangGraph Execution Pipeline

```mermaid
flowchart TD
    A["detection_node\n(structured DetectionOutput)"] --> B["investigate_node\n(read-only tool calling, max 3 rounds)"]
    B --> C["rca_node\n(structured RCAOutput + citations)"]
    C -->|"confidence < 0.8\n(max 1 pass)"| D["retrieval_node\n(Hybrid BM25 + Dense RRF)"]
    D --> C
    C -->|"confidence >= 0.8\nor post-retrieval"| E["resolution_node\n(postmortem + allowlisted RemediationAction)"]
    E --> P{{"SQLite Checkpoint Pause\ninterrupt_before=['execute']"}}
    P -->|"POST /approve\n(dry_run or live)"| F["execute_node\n(allowlisted action only)"]
    P -->|"POST /reject"| R["status = rejected\n(audit logged, never executed)"]
    F --> G["verify_node\n(SLO recovery check)"]
    G -->|"recovered = true"| H["status = resolved\n+ auto-index postmortem into RAG"]
    G -->|"recovered = false"| I["status = failed\n(escalate to on-call)"]
```

---

## Project Structure

```text
SentinelOps AI/
├── backend/
│   ├── run.py                          # Entrypoint (reads HOST/PORT/DEBUG from config)
│   ├── assistant.py                    # Async voice/command router (/assistant/interpret & /query)
│   ├── requirements.txt                # Python dependencies
│   ├── .env.example                    # Environment variable template (never commit .env)
│   ├── app/
│   │   ├── main.py                     # FastAPI routes (v3 HITL/webhook/metrics + legacy simulator)
│   │   ├── config.py                   # Env config, pricing table, allowlist & SLO thresholds
│   │   ├── auth.py                     # Constant-time X-API-Key & X-Webhook-Secret dependencies
│   │   ├── db.py                       # SQLite schema & CRUD (10 tables)
│   │   ├── executor.py                 # Allowlisted remediation executor + SLO verifier
│   │   ├── schemas.py                  # REST request/response Pydantic models
│   │   ├── agents/
│   │   │   ├── llm.py                  # Gemini/OpenAI factories + ainvoke_structured() telemetry
│   │   │   ├── schemas.py              # DetectionOutput, RCAOutput, RemediationAction, ResolutionOutput
│   │   │   ├── state.py                # AgentSwarmState TypedDict
│   │   │   ├── checkpointer.py         # Durable SQLiteCheckpointSaver for LangGraph
│   │   │   ├── tools.py                # Read-only diagnostic tools (Prometheus, health, docker, git, RAG)
│   │   │   └── graph.py                # Compiled diagnostic + HITL LangGraph workflows & SSE streamer
│   │   ├── rag/
│   │   │   ├── runbooks.json           # 15 seeded SRE runbooks & historical incidents
│   │   │   ├── vector_store.py         # Baseline TF-IDF cosine-similarity retriever
│   │   │   └── hybrid.py               # Okapi BM25, SQLite-cached Dense, RRF fusion, postmortem indexer
│   │   └── simulator/
│   │       ├── engine.py               # In-memory simulator for the 5 preset UI scenarios
│   │       └── incidents.py            # Preset scenario definitions
│   ├── evals/
│   │   ├── dataset.json                # 28 labeled queries (exact error codes + symptom paraphrases)
│   │   ├── run_eval.py                 # Ablation runner (tfidf vs bm25 vs dense vs hybrid) + CI gate
│   │   └── report.md                   # Generated reproducible benchmark report
│   └── tests/
│       └── test_sentinelops.py         # 11 unit & integration tests (offline deterministic)
├── lab/
│   ├── demo_service/                   # Real FastAPI + Postgres pool + Prometheus /metrics + fault routes
│   ├── prometheus/                     # Scrape config & PromQL alert rules
│   └── alertmanager/                   # Webhook routing into SentinelOps backend
├── frontend/                           # React 19 + TypeScript + Tailwind dashboard
├── docker-compose.yml                  # Full stack + observability lab on non-conflicting ports
├── .github/workflows/ci.yml            # CI: compile check, backend tests, eval gate, frontend build
├── DPR.md                              # Deep technical report, schema, design trade-offs & interview prep
└── README.md                           # You are here
```

---

### Real Docker Lab Run Highlight (`INC-DFC77195` — Full 7-Container Compose, `status: resolved`)
Injected a real PostgreSQL connection pool leak (`POST :8090/fault/db-leak` → `8/8` connections held, `/api/pay` HTTP **503**):
- **Prometheus → Alertmanager** fired `DemoServiceDbPoolExhausted` and **automatically POSTed the webhook** into the containerized backend (`INC-DFC77195`, zero manual webhook call).
- **`gemini-2.5-flash` ran live investigation** (reading `/health`, Prometheus, git commits via read-only `.git` mount, and `hybrid-bm25-dense-rrf` runbooks; `docker-cli` fixed & verified inside backend container for `docker logs`/`inspect`).
- **Real token/cost total (all 4 LLM nodes including tool loop):** `4,265` input / `1,057` output tokens, **`$0.003922`** equiv. paid cost (\$0 on Gemini free tier).
- **Live approved fix (`dry_run: false`)** called `POST /fault/reset` (`12.51ms`, HTTP 200) → **`released_connections: 8`**, `/health` pool `0.0`, `/api/pay` **`{"status":"paid"}`**.
- **Upgraded SLO Verifier (`verify_slo_recovery`):** Returned **`recovered: true` / `status: resolved`** after **2 consecutive clean checks** (live `/health`, live `/api/pay` HTTP 200, Prometheus `up == 1` & `pool == 0`, and `new_5xx_delta == 0.0` — even while `trailing_1m_error_rate_pct` was still `55.77%` from pre-fix 503s). See **[PROOF/](PROOF/)** for raw exported evidence and [DPR.md](DPR.md) for full details.

## Retrieval Evaluation Results

Generated by `backend/evals/run_eval.py --modes tfidf,bm25,dense,hybrid --write-report` over **15 runbooks** and **28 labeled queries** (see [backend/evals/report.md](backend/evals/report.md)):

| Retriever | Effective Mode | Recall@1 | Recall@3 | MRR | Avg Latency |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `tfidf` | `tfidf` | 92.9% | 100.0% | 0.964 | 3.73ms |
| `bm25` | `bm25` | 92.9% | 100.0% | 0.964 | 2.73ms |
| `dense` | `models/gemini-embedding-001` | 100.0% | 100.0% | 1.000 | 919.76ms |
| `hybrid` | `hybrid-bm25-dense-rrf` | 100.0% | 100.0% | 1.000 | 769.54ms |

*(Offline CI mode uses `bm25 + tfidf` RRF and achieves **96.4% Recall@1**, **100.0% Recall@3**, and **0.982 MRR** in **2.85ms**.)*

---

## Quickstart

### 1. Local Backend (no Docker required)
```bash
cd backend
cp .env.example .env            # Add GEMINI_API_KEY (optional; offline fallback works without it)
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
PORT=8001 python run.py         # Check http://localhost:8001/api/health
```

### 2. Local Frontend
```bash
cd frontend
cp .env.example .env            # Set VITE_API_URL=http://localhost:8001 if using port 8001
npm install
npm run dev                     # http://localhost:5173
```

### 3. Full Docker Observability Lab (non-conflicting ports)
```bash
docker compose up --build
```
Services exposed:
- **Dashboard:** `http://localhost:8080`
- **Backend API / Swagger:** `http://localhost:8001/docs`
- **Demo Service (with real Postgres pool):** `http://localhost:8090/health` & `/metrics`
- **Prometheus:** `http://localhost:9090`
- **Alertmanager:** `http://localhost:9093`
- **Lab PostgreSQL:** `localhost:5433`

### 4. Walk Through a Real HITL Incident via `curl`
```bash
# 1. Simulate an Alertmanager webhook firing (send twice to verify deduplication)
curl -X POST http://localhost:8001/api/webhooks/alertmanager \
  -H "Content-Type: application/json" \
  -d '{"alerts":[{"status":"firing","labels":{"alertname":"DemoServiceDbPoolExhausted","service":"sentinelops-demo-service","severity":"critical"},"annotations":{"description":"DB pool exhausted"},"fingerprint":"demo-fp-1"}]}'

# 2. List the multi-incident queue
curl http://localhost:8001/api/incidents/active

# 3. Investigate (runs async LLM + tools + hybrid RAG, pauses before execute)
curl -X POST http://localhost:8001/api/incidents/active/<INC_ID>/investigate

# 4. Approve remediation (use dry_run: true without the lab running, false with Docker lab up)
curl -X POST http://localhost:8001/api/incidents/active/<INC_ID>/approve \
  -H "Content-Type: application/json" \
  -d '{"operator":"arjun","comment":"Verified root cause","dry_run":true}'

# 5. Inspect real recorded node latency, tokens, and USD cost
curl http://localhost:8001/api/runs/metrics
```

---

## Testing & Verification

```bash
# Backend unit & integration tests (11 tests, offline deterministic)
cd backend
./venv/bin/python -m unittest discover -s tests -v

# Retrieval evaluation benchmark (add --offline for deterministic CI check)
./venv/bin/python evals/run_eval.py --offline --modes tfidf,bm25,hybrid --min-recall3 0.70

# Frontend typecheck & production build
cd ../frontend
npx tsc -b --noEmit && npm run build
```

For a deep walkthrough of every subsystem, database table, security control, design trade-off, and interview Q&A, read **[DPR.md](DPR.md)**.

---

Developed by **Arjun R**.
