# SentinelOps AI — Multi-Agent DevOps Incident Response Swarm

SentinelOps AI is an autonomous SRE (Site Reliability Engineering) command center built with **FastAPI**, **LangGraph**, **SQLite**, and **React + TypeScript + Tailwind CSS**.

It simulates realistic production outages, executes a compiled LangGraph state machine (`detection → rca ⇄ retrieval → resolution`), retrieves runbooks from a local SQLite-backed TF-IDF vector store, generates Markdown postmortems (via Gemini/OpenAI or deterministic offline fallback), and persists incidents and audit history across restarts.

---

## Architecture

```text
React/Vite Dashboard ──HTTP / SSE──▶ FastAPI Backend (backend/app/main.py)
                                        ├── SimulatorEngine (built-in + persisted custom faults)
                                        ├── LangGraph Swarm (backend/app/agents/graph.py)
                                        │     ├── detection_node   (Gemini/OpenAI + fallback)
                                        │     ├── rca_node         (confidence < 0.8 routes to retrieval)
                                        │     ├── retrieval_node   (SQLite TF-IDF LocalVectorStore)
                                        │     └── resolution_node  (Markdown postmortem + shell commands)
                                        ├── Assistant Router (/assistant/interpret & /assistant/query)
                                        └── SQLite Persistence (runbooks, custom_incidents, postmortems, events)
```

---

## Key Features

- **Real LangGraph execution**: `run_swarm_and_stream()` runs `swarm_app.astream(..., stream_mode="updates")` with loop guards (`iteration_count` + `recursion_limit`).
- **Live LLM + graceful fallback**: Uses `GEMINI_API_KEY` or `OPENAI_API_KEY` when configured (`LLM_PROVIDER=auto|gemini|openai|none`), and falls back cleanly to deterministic scenario/custom-incident analysis if offline or an API call fails.
- **SQLite persistence**: Runbooks, custom incident scenarios, postmortem audit history, and timeline events persist across restarts.
- **Custom incident configurator**: Register, trigger, diagnose, and delete custom incidents from the dashboard.
- **Dynamic theming & UI**: Five themes wired to CSS variables via Tailwind (`obsidian`, `nebula`, `crimson`, `matrix`, `amber`), fixed per-service sparklines, safe Markdown rendering with fenced code blocks and tables, and simulated SSH remediation shell driven by swarm output.
- **Voice & command uplink**: Wired to `/assistant/interpret` and `/assistant/query` with active incident/metric context and clean unmount lifecycle handling.

---

## Quickstart (Local)

### 1. Backend
```bash
cd backend
cp .env.example .env   # optional: add GEMINI_API_KEY or OPENAI_API_KEY
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python run.py
```
Backend runs on `http://localhost:8000` (health check: `GET /api/health`).

### 2. Frontend
```bash
cd frontend
cp .env.example .env   # defaults VITE_API_URL=http://localhost:8000
npm install
npm run dev
```
Frontend runs on `http://localhost:5173`.

### 3. Docker Compose
```bash
docker compose up --build
```
Serves the dashboard on `http://localhost:8080` (with `/api` and `/assistant` proxied to FastAPI).

---

## Running Tests & Verification

Backend test suite (stdlib `unittest` + FastAPI `TestClient`):
```bash
cd backend
venv/bin/python -m unittest discover -s tests -v
```

Frontend typecheck & production build:
```bash
cd frontend
npx tsc -b --noEmit && npm run build
```

---

## Authorship

Developed by **Arjun R**.
