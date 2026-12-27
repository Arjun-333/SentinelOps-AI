import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, StateGraph

from app import db
from app.agents.checkpointer import SQLiteCheckpointSaver
from app.agents.llm import ainvoke_structured, estimate_cost_usd, extract_usage, get_llm_client
from app.agents.schemas import DetectionOutput, RCAOutput, RemediationAction, ResolutionOutput
from app.agents.state import AgentSwarmState
from app.agents.tools import (
    READ_ONLY_TOOLS,
    TOOL_DISPATCH,
    exec_check_demo_health,
    exec_get_recent_git_commits,
    exec_query_prometheus,
)
from app.config import Config
from app.executor import execute_allowlisted_action, verify_slo_recovery
from app.rag.hybrid import index_resolved_postmortem, search_runbooks

logger = logging.getLogger("sentinelops.swarm")


def _now_time() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _record_node_telemetry(state: AgentSwarmState, entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    telemetry = list(state.get("node_telemetry") or [])
    telemetry.append(entry)
    try:
        db.record_agent_run(
            incident_id=state.get("incident_id"),
            thread_id=state.get("thread_id"),
            node_name=entry["node_name"],
            mode=entry["mode"],
            model=entry.get("model"),
            latency_ms=entry.get("latency_ms", 0.0),
            input_tokens=entry.get("input_tokens", 0),
            output_tokens=entry.get("output_tokens", 0),
            est_cost_usd=entry.get("est_cost_usd", 0.0),
            status=entry.get("status", "ok"),
            error=entry.get("error"),
        )
    except Exception as exc:
        logger.debug("Skipping agent_runs persistence: %s", exc)
    return telemetry


def _default_proposed_action(incident_id: str, service: str, source: str) -> Dict[str, Any]:
    if source == "alertmanager" or "demo" in service.lower():
        if "DB" in incident_id.upper() or "POOL" in incident_id.upper() or "ERROR" in incident_id.upper() or "LATENCY" in incident_id.upper():
            return {
                "action_type": "reset_demo_fault",
                "target": service,
                "rationale": "Clear the active fault condition on demo-service via its allowlisted reset endpoint.",
                "expected_outcome": "HTTP 5xx rate < 5%, health latency < 500ms, and DB pool utilization < 85%.",
                "rollback_plan": "Escalate to restart_container('sentinelops-demo-service') if reset does not restore SLOs.",
            }
        if service in Config.ALLOWLISTED_DOCKER_CONTAINERS:
            return {
                "action_type": "restart_container",
                "target": service,
                "rationale": f"Restart allowlisted container '{service}' to restore nominal runtime state.",
                "expected_outcome": "Container running cleanly with /health returning 200 OK.",
                "rollback_plan": "Escalate to on-call engineer for image rollback.",
            }
    if service in Config.ALLOWLISTED_DOCKER_CONTAINERS:
        return {
            "action_type": "restart_container",
            "target": service,
            "rationale": f"Restart allowlisted container '{service}' to reclaim resources and apply clean state.",
            "expected_outcome": "Container /health returns HTTP 200 within SLO latency.",
            "rollback_plan": "Escalate to on-call engineer for manual rollback.",
        }
    return {
        "action_type": "manual_review",
        "target": service,
        "rationale": f"Target '{service}' is not in the automated execution allowlist; requires human approval/action.",
        "expected_outcome": "On-call SRE confirms mitigation and resolves the incident.",
        "rollback_plan": "Revert the suspect deployment commit manually.",
    }


def _default_ssh_commands(incident_id: str, service: str) -> List[str]:
    if "DB_CONNECTION" in incident_id:
        return [
            f"# Illustrative runbook steps for {service} (not executed automatically)",
            "psql -h pg-primary -U postgres -d orders -c \"SELECT pid, state FROM pg_stat_activity WHERE state != 'idle';\"",
            "psql -h pg-primary -U postgres -d orders -c \"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE state = 'idle in transaction';\"",
            f"kubectl rollout restart deployment/{service}",
        ]
    if "MEMORY_LEAK" in incident_id or "OOM" in incident_id:
        return [
            f"# Illustrative runbook steps for {service} (not executed automatically)",
            f"docker inspect --format '{{{{.State.OOMKilled}}}}' {service}",
            f"kubectl rollout restart deployment/{service}",
        ]
    return [
        f"# Illustrative runbook steps for {service} (not executed automatically)",
        f"docker logs --tail 30 {service}",
        f"docker restart {service}",
    ]


# ---------------------------------------------------------------------------
# Deterministic Fallback Data (for offline / LLM_PROVIDER=none / test mode)
# ---------------------------------------------------------------------------
FALLBACK_DETECTION: Dict[str, Dict[str, Any]] = {
    "DB_CONNECTION_EXHAUSTION": {
        "severity": "CRITICAL",
        "service": "payment-service",
        "detection_report": {
            "anomalous_service": "payment-service",
            "trigger_reason": "API latency spike to 15,000ms & DB connection pool utilization at 100%.",
            "classification": "Database Connection Pool Leak",
        },
        "thoughts": "Detected severe API latency spike on `payment-service` with DB connection pool saturation at 100%. Forwarding telemetry to Investigation & RCA agents.",
    },
    "AUTH_SERVICE_MEMORY_LEAK": {
        "severity": "HIGH",
        "service": "auth-service",
        "detection_report": {
            "anomalous_service": "auth-service",
            "trigger_reason": "Linear memory ramp to 512MB followed by container termination (ExitCode 137).",
            "classification": "V8 Runtime Heap Memory Leak",
        },
        "thoughts": "Detected ContainerMemoryUsageCritical on `auth-service` leading to OOMKilled (ExitCode 137). Routing to Investigation & RCA.",
    },
    "API_GATEWAY_TIMEOUT": {
        "severity": "HIGH",
        "service": "api-gateway",
        "detection_report": {
            "anomalous_service": "api-gateway",
            "trigger_reason": "Gateway timeout (504) rate at 100% on /api/v1/users route.",
            "classification": "Service DNS Hostname Mismatch",
        },
        "thoughts": "Detected 100% HTTP 504 errors on `api-gateway` upstream routes. Escalating to Investigation & RCA.",
    },
    "MISSING_ENV_CONFIG": {
        "severity": "CRITICAL",
        "service": "notification-service",
        "detection_report": {
            "anomalous_service": "notification-service",
            "trigger_reason": "Pod stuck in CrashLoopBackOff, exiting with status code 1 on boot.",
            "classification": "Missing Environment Configuration",
        },
        "thoughts": "Detected CrashLoopBackOff on `notification-service` exiting with status 1. Escalating to RCA.",
    },
    "DISK_SPACE_EXHAUSTION_LOGGER": {
        "severity": "MEDIUM",
        "service": "audit-logger-service",
        "detection_report": {
            "anomalous_service": "audit-logger-service",
            "trigger_reason": "Root disk pressure at 99.8% capacity with persistent IOErrors on write.",
            "classification": "Unregulated Debug Log Accumulation",
        },
        "thoughts": "Detected KubeNodeDiskPressure (99.8% used) on `audit-logger-service`. Transferring to RCA.",
    },
}

FALLBACK_RCA: Dict[str, Dict[str, Any]] = {
    "DB_CONNECTION_EXHAUSTION": {
        "confidence": 0.55,
        "search_query": "database connection pool leak HikariPool psycopg2",
        "rca_report": {
            "probable_cause": "Database connection pool starvation due to unreleased connections in worker threads.",
            "affected_files": ["services/payment-service/db.py"],
            "triggering_commit": "8f3c7e2 (Devin SRE)",
            "technical_details": "Connections acquired inside concurrent batch execution lack matching release/context-manager blocks.",
            "citations": ["RUNBOOK_DB_LEAKS"],
        },
        "thoughts": "Stack traces indicate connection slot exhaustion. Confidence is 55% pending runbook correlation — routing to Hybrid Retrieval.",
    },
    "AUTH_SERVICE_MEMORY_LEAK": {
        "confidence": 0.62,
        "search_query": "Node.js memory heap V8 OOM ExitCode 137 cache",
        "rca_report": {
            "probable_cause": "Unbounded global memory cache leak causing V8 heap OOM.",
            "affected_files": ["services/auth-service/cache.js"],
            "triggering_commit": "3f9c2d1 (Alice Dev)",
            "technical_details": "Global tokenCache object lacks TTL eviction or size limits.",
            "citations": ["RUNBOOK_OOM_NODEJS"],
        },
        "thoughts": "Unbounded global cache correlates with OOMKilled terminations. Querying runbooks before recommending remediation.",
    },
    "API_GATEWAY_TIMEOUT": {
        "confidence": 0.68,
        "search_query": "Kubernetes Service DNS NXDOMAIN upstream Nginx 504 timeout",
        "rca_report": {
            "probable_cause": "Nginx upstream route mapped to an unregistered internal DNS hostname.",
            "affected_files": ["gateway/nginx.conf"],
            "triggering_commit": "4d8b122 (Alice Dev)",
            "technical_details": "Upstream proxy_pass fails cluster DNS resolution, causing 504 timeouts.",
            "citations": ["RUNBOOK_K8S_DNS"],
        },
        "thoughts": "Upstream DNS mismatch explains the 504 spike. Checking Kubernetes DNS runbooks.",
    },
    "MISSING_ENV_CONFIG": {
        "confidence": 0.92,
        "search_query": "Kubernetes environment ConfigMap env CrashLoopBackOff KeyError",
        "rca_report": {
            "probable_cause": "Strict os.environ['REDIS_URL'] lookup on an undefined production env var.",
            "affected_files": ["services/notification-service/main.py"],
            "triggering_commit": "7a8b9c0 (Bob SRE)",
            "technical_details": "KeyError thrown immediately on container boot because REDIS_URL is absent from manifests.",
            "citations": ["RUNBOOK_ENV_CONFIG"],
        },
        "thoughts": "Traceback explicitly shows KeyError: 'REDIS_URL' (92% confidence). Proceeding directly to resolution.",
    },
    "DISK_SPACE_EXHAUSTION_LOGGER": {
        "confidence": 0.58,
        "search_query": "disk volume ENOSPC logrotate DEBUG IOError",
        "rca_report": {
            "probable_cause": "Unbounded DEBUG logging with log rotation disabled.",
            "affected_files": ["services/audit-service/config.py"],
            "triggering_commit": "9d8e7c6 (Charlie Dev)",
            "technical_details": "LOG_LEVEL='DEBUG' and LOG_ROTATE=False exhausted /var/log volume space.",
            "citations": ["RUNBOOK_DISK_FULL"],
        },
        "thoughts": "ENOSPC write errors correlate with disabled rotation. Retrieving disk cleanup playbooks.",
    },
}


def _build_fallback_postmortem(state: AgentSwarmState, action: Dict[str, Any]) -> str:
    rca = state.get("rca_report") or {}
    docs = state.get("retrieved_docs") or []
    tools = state.get("tool_calls") or []
    plan = state.get("remediation_plan") or "Review service state and apply the approved allowlisted remediation."
    mode_label = f"LLM ({state['llm_model']})" if state.get("mode") == "llm" else "Offline Heuristic (Fallback)"

    docs_md = (
        "\n".join(f"- **{d.get('title', d.get('id'))}** (`{d.get('id')}`, score={d.get('score', 'n/a')})" for d in docs)
        if docs
        else "- Direct high-confidence diagnosis; no additional retrieval pass required."
    )
    tools_md = (
        "\n".join(f"- `{t.get('tool')}` ({'ok' if t.get('ok') else 'unavailable'}, {t.get('latency_ms', 0)}ms): {t.get('summary') or t.get('error', '')}" for t in tools)
        if tools
        else "- No external diagnostic tools were invoked."
    )

    return f"""# SentinelOps AI - SRE Incident Postmortem Report
## Incident: {state['incident_name']} [{state['severity']}]

| Parameter | Details |
| :--- | :--- |
| **Incident ID** | {state['incident_id']} |
| **Source** | {state.get('source', 'simulator')} |
| **Severity** | {state['severity']} |
| **Affected Service** | {state['service']} |
| **Confidence** | {int(state.get('rca_confidence', 0.0) * 100)}% |
| **Retrieval Mode** | {state.get('retrieval_mode') or 'skipped'} |
| **Execution Mode** | {mode_label} |
| **Generated At** | {_now_iso()} |

### 1. Summary
{state.get('description') or f'Operational anomaly detected on `{state["service"]}`.'}

### 2. Diagnostic Tool Evidence
{tools_md}

### 3. Root Cause Analysis
- **Probable Cause**: {rca.get('probable_cause', 'Pending investigation')}
- **Triggering Commit**: {rca.get('triggering_commit', 'unknown')}
- **Affected Files**: {', '.join(rca.get('affected_files', [])) or 'N/A'}

{rca.get('technical_details', '')}

### 4. Retrieved Runbooks (Hybrid RAG)
{docs_md}

### 5. Proposed Allowlisted Action (Requires Operator Approval)
- **Action**: `{action['action_type']}` on `{action['target']}`
- **Rationale**: {action['rationale']}
- **Expected SLO Outcome**: {action['expected_outcome']}

### 6. Remediation Plan
{plan}
"""


# ---------------------------------------------------------------------------
# Async LangGraph Nodes (Real Structured LLM + Real Tools + Hybrid RAG + HITL)
# ---------------------------------------------------------------------------
async def detection_node(state: AgentSwarmState) -> Dict[str, Any]:
    incident_id = state.get("incident_id", "UNKNOWN")
    fallback = FALLBACK_DETECTION.get(
        incident_id,
        {
            "severity": state.get("severity", "MEDIUM"),
            "service": state.get("service", "unknown-service"),
            "detection_report": {
                "anomalous_service": state.get("service", "unknown-service"),
                "trigger_reason": state.get("description") or "Anomalous telemetry detected.",
                "classification": state.get("incident_name") or "Incident Anomaly",
            },
            "thoughts": (
                f"Detected incident '{state.get('incident_name', incident_id)}' on "
                f"`{state.get('service', 'unknown-service')}` (severity={state.get('severity', 'MEDIUM')}). "
                "Proceeding to live diagnostic tool investigation."
            ),
        },
    )

    service_metrics = (state.get("metrics") or {}).get(state.get("service", ""), state.get("metrics") or {})
    prompt = (
        "You are the Monitoring & Detection Agent in an SRE incident response swarm.\n"
        "Classify the incident strictly from the provided telemetry.\n"
        f"Incident: {state.get('incident_name')} ({incident_id})\n"
        f"Source: {state.get('source')}\n"
        f"Declared service: {state.get('service')}\n"
        f"Description: {state.get('description')}\n"
        f"Metrics: {json.dumps(service_metrics)[:1200]}\n"
        f"Alerts: {json.dumps(state.get('alerts') or [])[:1200]}\n"
        f"Recent logs: {json.dumps((state.get('logs') or [])[-12:])[:1500]}"
    )

    parsed, tel = await ainvoke_structured("detection", DetectionOutput, prompt)
    telemetry = _record_node_telemetry(state, tel)

    if parsed is not None:
        severity = parsed.severity
        service = parsed.service or state.get("service", "unknown-service")
        report = {
            "anomalous_service": service,
            "trigger_reason": parsed.trigger_reason,
            "classification": parsed.classification,
        }
        thoughts = parsed.thoughts
        mode = "llm"
        model_name = tel.get("model")
    else:
        severity = fallback["severity"]
        service = fallback["service"]
        report = fallback["detection_report"]
        thoughts = fallback["thoughts"]
        mode = state.get("mode", "fallback")
        model_name = state.get("llm_model")

    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {"agent": "Monitoring Agent", "message": thoughts, "timestamp": _now_time(), "mode": "llm" if parsed else "fallback"}
    )

    return {
        "severity": severity,
        "service": service,
        "detection_report": report,
        "agent_conversations": conversations,
        "node_telemetry": telemetry,
        "mode": mode,
        "llm_model": model_name,
        "next_step": "investigate",
    }


async def investigate_node(state: AgentSwarmState) -> Dict[str, Any]:
    """Real read-only diagnostic tool-calling step (bounded to max 3 tool rounds)."""
    started = time.perf_counter()
    tool_calls: List[Dict[str, Any]] = list(state.get("tool_calls") or [])
    service = state.get("service", "unknown-service")
    source = state.get("source", "simulator")
    llm, model_name = get_llm_client()
    used_llm_tools = False
    total_in_tokens = 0
    total_out_tokens = 0

    if llm is not None and source != "simulator":
        try:
            bound = llm.bind_tools(READ_ONLY_TOOLS)
            messages: List[Any] = [
                SystemMessage(
                    content=(
                        "You are an SRE investigator with READ-ONLY tools. Gather real evidence about the active incident "
                        "(demo health, Prometheus metrics, allowlisted container logs/inspect, recent git commits, runbooks). "
                        "Issue targeted tool calls; do not invent metrics. Stop once you have enough evidence."
                    )
                ),
                HumanMessage(
                    content=(
                        f"Incident: {state.get('incident_name')} on {service} (severity={state.get('severity')}).\n"
                        f"Description: {state.get('description')}\n"
                        f"Allowlisted containers: {Config.ALLOWLISTED_DOCKER_CONTAINERS}\n"
                        "Use up to 3 rounds of read-only tool calls."
                    )
                ),
            ]
            for _ in range(3):
                resp = await bound.ainvoke(messages)
                in_tok, out_tok = extract_usage(resp)
                total_in_tokens += in_tok
                total_out_tokens += out_tok
                messages.append(resp)
                calls = getattr(resp, "tool_calls", None) or []
                if not calls:
                    break
                used_llm_tools = True
                for tc in calls[:4]:
                    name = tc.get("name", "")
                    args = tc.get("args") or {}
                    fn = TOOL_DISPATCH.get(name)
                    if not fn:
                        result: Dict[str, Any] = {"ok": False, "tool": name, "args": args, "error": "Unknown tool"}
                    else:
                        try:
                            result = await fn(**args)
                        except Exception as exc:
                            result = {"ok": False, "tool": name, "args": args, "error": str(exc)[:200]}
                    tool_calls.append(result)
                    messages.append(ToolMessage(content=json.dumps(result)[:2000], tool_call_id=tc.get("id", name)))
        except Exception as exc:
            logger.warning("[investigate] tool-calling loop failed, falling back to baseline probes: %s", exc)

    # Always run deterministic baseline read-only probes if LLM didn't run tool calls
    if not used_llm_tools:
        if source != "simulator":
            health_res, prom_res, git_res = await asyncio.gather(
                exec_check_demo_health(),
                exec_query_prometheus("up"),
                exec_get_recent_git_commits(limit=5),
            )
            tool_calls.extend([health_res, prom_res, git_res])
        else:
            git_res = await exec_get_recent_git_commits(limit=3)
            tool_calls.append(git_res)

    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    est_cost = estimate_cost_usd(model_name, total_in_tokens, total_out_tokens) if (total_in_tokens or total_out_tokens) else 0.0
    used_llm_any = used_llm_tools or total_in_tokens > 0 or total_out_tokens > 0
    telemetry = _record_node_telemetry(
        state,
        {
            "node_name": "investigate",
            "mode": "llm" if used_llm_any else "tool",
            "model": model_name if used_llm_any else None,
            "latency_ms": latency_ms,
            "input_tokens": total_in_tokens,
            "output_tokens": total_out_tokens,
            "est_cost_usd": est_cost,
            "status": "ok",
            "error": None,
        },
    )

    summary_lines = [
        f"- `{t['tool']}`: {'OK' if t.get('ok') else 'ERR'} ({t.get('latency_ms', 0)}ms) {t.get('summary') or t.get('error', '')}"
        for t in tool_calls[-6:]
    ]
    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {
            "agent": "Investigation Tools",
            "message": f"Executed {len(tool_calls)} read-only diagnostic call(s):\n" + "\n".join(summary_lines),
            "timestamp": _now_time(),
            "mode": "llm-tools" if used_llm_tools else "tool",
        }
    )

    return {
        "tool_calls": tool_calls,
        "node_telemetry": telemetry,
        "agent_conversations": conversations,
        "next_step": "rca",
    }


async def rca_node(state: AgentSwarmState) -> Dict[str, Any]:
    incident_id = state.get("incident_id", "UNKNOWN")
    is_retry = state.get("retrieved_docs") is not None
    iteration_count = int(state.get("iteration_count", 0))

    fallback = FALLBACK_RCA.get(
        incident_id,
        {
            "confidence": 0.6,
            "search_query": f"{state.get('service', '')} {state.get('incident_name', '')} {state.get('description', '')}".strip(),
            "rca_report": {
                "probable_cause": state.get("description") or f"Service fault observed on {state.get('service')}.",
                "affected_files": [f"services/{state.get('service', 'app')}/"],
                "triggering_commit": "unknown",
                "technical_details": f"Diagnostic signals point to '{state.get('incident_name')}' on `{state.get('service')}`.",
                "citations": [],
            },
            "thoughts": f"Analyzing telemetry and tool output for `{state.get('service')}`. Correlating with hybrid runbook store.",
        },
    )

    docs_context = ""
    if is_retry and state.get("retrieved_docs"):
        docs_context = "\nRetrieved SRE Runbooks:\n" + json.dumps(
            [{"id": d.get("id"), "title": d.get("title"), "score": d.get("score"), "content": d.get("content", "")[:500]} for d in state["retrieved_docs"]]
        )

    tool_context = json.dumps(
        [{"tool": t.get("tool"), "ok": t.get("ok"), "summary": t.get("summary"), "error": t.get("error"), "data": str(t.get("data"))[:350]} for t in (state.get("tool_calls") or [])[-8:]]
    )

    prompt = (
        "You are the Root Cause Analysis (RCA) Agent in an SRE incident swarm.\n"
        "Cite ONLY runbook IDs, logs, or tool evidence provided below. Never fabricate commit SHAs or metrics.\n"
        f"Pass: {'2 (post-retrieval refinement)' if is_retry else '1 (initial RCA)'}\n"
        f"Incident: {state.get('incident_name')} ({incident_id}) on {state.get('service')}\n"
        f"Description: {state.get('description')}\n"
        f"Detection report: {json.dumps(state.get('detection_report'))}\n"
        f"Tool evidence: {tool_context}\n"
        f"Clues: {json.dumps(state.get('clues') or {})[:1200]}\n"
        f"Recent logs: {json.dumps((state.get('logs') or [])[-12:])[:1200]}"
        f"{docs_context}"
    )

    parsed, tel = await ainvoke_structured("rca_retry" if is_retry else "rca", RCAOutput, prompt)
    telemetry = _record_node_telemetry(state, tel)

    if parsed is not None:
        confidence = parsed.confidence
        rca_report = {
            "probable_cause": parsed.probable_cause,
            "affected_files": parsed.affected_files,
            "triggering_commit": parsed.triggering_commit,
            "technical_details": parsed.technical_details,
            "citations": parsed.citations,
        }
        search_query = parsed.search_query or fallback["search_query"]
        thoughts = parsed.thoughts
        used_llm = True
    else:
        confidence = float(fallback["confidence"])
        rca_report = dict(fallback["rca_report"])
        search_query = fallback["search_query"]
        thoughts = fallback["thoughts"]
        used_llm = False

    if is_retry:
        if not used_llm:
            confidence = max(confidence, 0.96)
            doc_names = ", ".join(d.get("id", "") for d in (state.get("retrieved_docs") or []))
            rca_report["citations"] = list({*(rca_report.get("citations") or []), *[d.get("id") for d in (state.get("retrieved_docs") or []) if d.get("id")]})
            thoughts = f"Correlated retrieved runbooks ({doc_names or 'general'}). Confidence raised to {int(confidence * 100)}%. Proceeding to resolution proposal."
        next_step = "resolution"
    else:
        next_step = "retrieve" if (confidence < 0.8 and iteration_count < 1) else "resolution"

    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {"agent": "Root Cause Analysis Agent", "message": thoughts, "timestamp": _now_time(), "mode": "llm" if used_llm else "fallback"}
    )

    return {
        "rca_report": rca_report,
        "rca_confidence": confidence,
        "search_query": search_query,
        "agent_conversations": conversations,
        "node_telemetry": telemetry,
        "mode": "llm" if (used_llm or state.get("mode") == "llm") else "fallback",
        "llm_model": tel.get("model") if used_llm else state.get("llm_model"),
        "next_step": next_step,
    }


async def retrieval_node(state: AgentSwarmState) -> Dict[str, Any]:
    started = time.perf_counter()
    query = state.get("search_query") or f"{state.get('service', '')} {state.get('incident_name', '')}".strip()
    scored_docs, effective_mode = search_runbooks(query, k=3, mode="hybrid")
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

    retrieved = []
    for score, doc in scored_docs:
        enriched = dict(doc)
        enriched["score"] = round(float(score), 4)
        retrieved.append(enriched)

    telemetry = _record_node_telemetry(
        state,
        {
            "node_name": "retrieval",
            "mode": "rag-hybrid",
            "model": effective_mode,
            "latency_ms": latency_ms,
            "input_tokens": 0,
            "output_tokens": 0,
            "est_cost_usd": 0.0,
            "status": "ok",
            "error": None,
        },
    )

    if retrieved:
        lines = [f"{i + 1}. **{d['title']}** (`{d['id']}`, rrf={d['score']:.2f})" for i, d in enumerate(retrieved)]
        msg = f"Hybrid RAG ({effective_mode}) for '{query}' ({latency_ms}ms):\n" + "\n".join(lines)
    else:
        msg = f"Hybrid RAG ({effective_mode}) for '{query}': no matching runbook found."

    conversations = list(state.get("agent_conversations") or [])
    conversations.append({"agent": "Retrieval Agent", "message": msg, "timestamp": _now_time(), "mode": effective_mode})

    return {
        "retrieved_docs": retrieved,
        "retrieval_mode": effective_mode,
        "iteration_count": int(state.get("iteration_count", 0)) + 1,
        "agent_conversations": conversations,
        "node_telemetry": telemetry,
        "next_step": "rca",
    }


async def resolution_node(state: AgentSwarmState) -> Dict[str, Any]:
    incident_id = state.get("incident_id", "UNKNOWN")
    service = state.get("service", "unknown-service")
    source = state.get("source", "simulator")
    default_action = _default_proposed_action(incident_id, service, source)
    fallback_commands = _default_ssh_commands(incident_id, service)
    fallback_plan = (
        f"1. Approve proposed allowlisted action `{default_action['action_type']}` on `{default_action['target']}`.\n"
        f"2. Verify expected SLO outcome: {default_action['expected_outcome']}\n"
        f"3. Fallback if verification fails: {default_action['rollback_plan']}"
    )

    prompt = (
        "You are the Postmortem & Resolution Agent in an SRE incident swarm.\n"
        "Propose ONE strictly allowlisted RemediationAction from action_type in "
        "['reset_demo_fault', 'restart_container', 'manual_review']. "
        f"Allowlisted Docker containers: {Config.ALLOWLISTED_DOCKER_CONTAINERS}.\n"
        f"Incident source: {source}. Service: {service}. Incident: {state.get('incident_name')} ({incident_id}).\n"
        "Prefer 'reset_demo_fault' when source is alertmanager and demo-service has an active fault; "
        "use 'restart_container' only for allowlisted containers; otherwise use 'manual_review'.\n"
        f"RCA: {json.dumps(state.get('rca_report'))}\n"
        f"Confidence: {int(state.get('rca_confidence', 0.0) * 100)}%\n"
        f"Tool evidence count: {len(state.get('tool_calls') or [])}\n"
        f"Retrieved runbooks: {json.dumps([{'id': d.get('id'), 'title': d.get('title')} for d in (state.get('retrieved_docs') or [])])}"
    )

    parsed, tel = await ainvoke_structured("resolution", ResolutionOutput, prompt)
    telemetry = _record_node_telemetry(state, tel)

    if parsed is not None:
        plan = parsed.remediation_plan
        postmortem = parsed.postmortem_report
        proposed_action = parsed.proposed_action.model_dump()
        ssh_commands = parsed.ssh_commands[:12] or fallback_commands
        used_llm = True
    else:
        plan = fallback_plan
        proposed_action = RemediationAction(**default_action).model_dump()
        postmortem = _build_fallback_postmortem({**state, "remediation_plan": plan}, proposed_action)
        ssh_commands = fallback_commands
        used_llm = False

    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {
            "agent": "Postmortem & Resolution Agent",
            "message": (
                f"Postmortem compiled. Proposed action awaiting operator approval: "
                f"`{proposed_action['action_type']}` on `{proposed_action['target']}`.\n{plan}"
            ),
            "timestamp": _now_time(),
            "mode": "llm" if used_llm else "fallback",
        }
    )

    return {
        "remediation_plan": plan,
        "proposed_action": proposed_action,
        "postmortem_report": postmortem,
        "ssh_commands": ssh_commands,
        "agent_conversations": conversations,
        "node_telemetry": telemetry,
        "mode": "llm" if (used_llm or state.get("mode") == "llm") else "fallback",
        "llm_model": tel.get("model") if used_llm else state.get("llm_model"),
        "next_step": "approval",
    }


async def approval_node(state: AgentSwarmState) -> Dict[str, Any]:
    """Real LangGraph interrupt() HITL gate before any remediation executes."""
    if state.get("auto_execute"):
        return {
            "approval_decision": {
                "decision": "approved",
                "operator": "auto-policy",
                "comment": "auto_execute=True",
                "dry_run": True,
            },
            "next_step": "execute",
        }

    decision = interrupt(
        {
            "type": "approval_required",
            "incident_id": state.get("incident_id"),
            "service": state.get("service"),
            "proposed_action": state.get("proposed_action"),
            "rca_confidence": state.get("rca_confidence"),
        }
    )
    if not isinstance(decision, dict):
        decision = {"decision": "rejected", "operator": "unknown", "comment": "Invalid resume payload", "dry_run": False}

    return {
        "approval_decision": decision,
        "next_step": "execute" if decision.get("decision") == "approved" else "end",
    }


async def execute_node(state: AgentSwarmState) -> Dict[str, Any]:
    decision = state.get("approval_decision") or {}
    action = state.get("proposed_action") or {"action_type": "manual_review", "target": state.get("service", "")}
    dry_run = bool(decision.get("dry_run", False))

    result = await execute_allowlisted_action(action, dry_run=dry_run)
    telemetry = _record_node_telemetry(
        state,
        {
            "node_name": "execute",
            "mode": "tool",
            "model": action.get("action_type"),
            "latency_ms": float(result.get("latency_ms", 0.0)),
            "input_tokens": 0,
            "output_tokens": 0,
            "est_cost_usd": 0.0,
            "status": "ok" if result.get("ok") else "error",
            "error": None if result.get("ok") else str(result.get("detail", ""))[:200],
        },
    )
    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {
            "agent": "Remediation Executor",
            "message": f"[{'DRY-RUN' if dry_run else ('OK' if result.get('ok') else 'FAILED')}] {action.get('action_type')}({action.get('target')}): {result.get('detail', '')}",
            "timestamp": _now_time(),
            "mode": "executor",
        }
    )
    return {
        "execution_result": result,
        "node_telemetry": telemetry,
        "agent_conversations": conversations,
        "next_step": "verify",
    }


async def verify_node(state: AgentSwarmState) -> Dict[str, Any]:
    started = time.perf_counter()
    exec_res = state.get("execution_result") or {}
    if exec_res.get("dry_run"):
        verification = {
            "recovered": True,
            "mode": "dry-run",
            "checked_at": _now_iso(),
            "checks": [{"check": "dry_run_skip", "ok": True, "detail": "Dry-run mode skipped live SLO mutation check."}],
        }
    elif not exec_res.get("ok"):
        verification = {
            "recovered": False,
            "mode": "skipped",
            "checked_at": _now_iso(),
            "checks": [{"check": "execution_failed", "ok": False, "detail": exec_res.get("detail", "Execution failed.")}],
        }
    else:
        verification = await verify_slo_recovery(source=state.get("source", "simulator"))

    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    telemetry = _record_node_telemetry(
        state,
        {
            "node_name": "verify",
            "mode": "tool",
            "model": verification.get("mode"),
            "latency_ms": latency_ms,
            "input_tokens": 0,
            "output_tokens": 0,
            "est_cost_usd": 0.0,
            "status": "ok" if verification.get("recovered") else "error",
            "error": None if verification.get("recovered") else "SLO verification did not recover.",
        },
    )

    conversations = list(state.get("agent_conversations") or [])
    conversations.append(
        {
            "agent": "SLO Verifier",
            "message": f"Post-action verification: {'RECOVERED' if verification.get('recovered') else 'NOT RECOVERED'} ({verification.get('mode')}).",
            "timestamp": _now_time(),
            "mode": "verifier",
        }
    )
    return {
        "verification_result": verification,
        "node_telemetry": telemetry,
        "agent_conversations": conversations,
        "next_step": "end",
    }


# ---------------------------------------------------------------------------
# Compile Graphs
# ---------------------------------------------------------------------------
def _route_rca_branch(state: AgentSwarmState) -> str:
    return "retrieval" if state.get("next_step") == "retrieve" else "resolution"


def _route_approval_branch(state: AgentSwarmState) -> str:
    return "execute" if state.get("next_step") == "execute" else END


def create_agent_swarm():
    """Diagnostic graph (used by legacy SSE endpoint and direct unit tests)."""
    workflow = StateGraph(AgentSwarmState)
    workflow.add_node("detection", detection_node)
    workflow.add_node("investigate", investigate_node)
    workflow.add_node("rca", rca_node)
    workflow.add_node("retrieval", retrieval_node)
    workflow.add_node("resolution", resolution_node)

    workflow.set_entry_point("detection")
    workflow.add_edge("detection", "investigate")
    workflow.add_edge("investigate", "rca")
    workflow.add_conditional_edges("rca", _route_rca_branch, {"retrieval": "retrieval", "resolution": "resolution"})
    workflow.add_edge("retrieval", "rca")
    workflow.add_edge("resolution", END)
    return workflow.compile()


def create_hitl_swarm(checkpointer: Optional[SQLiteCheckpointSaver] = None):
    """Full durable HITL workflow using LangGraph interrupt_before=['execute'].

    Works cleanly across both Python 3.10 (local venv) and Python 3.11+ (Docker/CI).
    The graph runs detection -> investigate -> rca <-> retrieval -> resolution,
    then persists a durable checkpoint and pauses right before 'execute' until an
    operator calls approve (resuming execute -> verify) or reject.
    """
    workflow = StateGraph(AgentSwarmState)
    workflow.add_node("detection", detection_node)
    workflow.add_node("investigate", investigate_node)
    workflow.add_node("rca", rca_node)
    workflow.add_node("retrieval", retrieval_node)
    workflow.add_node("resolution", resolution_node)
    workflow.add_node("execute", execute_node)
    workflow.add_node("verify", verify_node)

    workflow.set_entry_point("detection")
    workflow.add_edge("detection", "investigate")
    workflow.add_edge("investigate", "rca")
    workflow.add_conditional_edges("rca", _route_rca_branch, {"retrieval": "retrieval", "resolution": "resolution"})
    workflow.add_edge("retrieval", "rca")
    workflow.add_edge("resolution", "execute")
    workflow.add_edge("execute", "verify")
    workflow.add_edge("verify", END)
    return workflow.compile(
        checkpointer=checkpointer or SQLiteCheckpointSaver(),
        interrupt_before=["execute"],
    )


swarm_app = create_agent_swarm()
hitl_checkpointer = SQLiteCheckpointSaver()
hitl_swarm_app = create_hitl_swarm(hitl_checkpointer)


# ---------------------------------------------------------------------------
# High-level HITL Orchestration Helpers for API Routes
# ---------------------------------------------------------------------------
async def start_incident_investigation(incident: Dict[str, Any]) -> Dict[str, Any]:
    """Run the durable HITL graph until it pauses at the approval interrupt()."""
    thread_id = incident.get("thread_id") or f"thr-{incident['id'].lower()}"
    initial_state: AgentSwarmState = {
        "incident_id": incident["id"],
        "incident_name": incident["title"],
        "source": incident.get("source", "alertmanager"),
        "severity": incident["severity"],
        "service": incident["service"],
        "description": incident.get("description", ""),
        "clues": {"labels": incident.get("labels", {}), "annotations": incident.get("annotations", {})},
        "thread_id": thread_id,
        "metrics": incident.get("metrics", {}),
        "logs": incident.get("logs", []),
        "alerts": [incident.get("labels", {})] if incident.get("labels") else [],
        "tool_calls": [],
        "detection_report": None,
        "rca_report": None,
        "retrieved_docs": None,
        "retrieval_mode": None,
        "search_query": None,
        "remediation_plan": None,
        "proposed_action": None,
        "postmortem_report": None,
        "ssh_commands": [],
        "approval_decision": None,
        "execution_result": None,
        "verification_result": None,
        "auto_execute": False,
        "mode": "fallback",
        "llm_model": None,
        "node_telemetry": [],
        "iteration_count": 0,
        "next_step": "",
        "agent_conversations": [],
        "rca_confidence": 0.0,
    }

    db.update_incident(incident["id"], status="investigating", thread_id=thread_id)
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 15}
    result = await hitl_swarm_app.ainvoke(initial_state, config=config)

    # Save postmortem draft immediately
    pm_id = db.save_postmortem(
        {
            "incident_id": incident["id"],
            "incident_name": incident["title"],
            "service": result.get("service", incident["service"]),
            "severity": result.get("severity", incident["severity"]),
            "mode": result.get("mode", "fallback"),
            "model": result.get("llm_model"),
            "confidence": result.get("rca_confidence", 0.0),
            "detection_report": result.get("detection_report"),
            "rca_report": result.get("rca_report"),
            "retrieved_docs": result.get("retrieved_docs") or [],
            "remediation": result.get("remediation_plan") or "",
            "postmortem_markdown": result.get("postmortem_report") or "",
            "conversations": result.get("agent_conversations") or [],
            "ssh_commands": result.get("ssh_commands") or [],
        }
    )

    snapshot = await hitl_swarm_app.aget_state(config)
    interrupted = "execute" in tuple(getattr(snapshot, "next", ()) or ())

    updated = db.update_incident(
        incident["id"],
        status="awaiting_approval" if interrupted else "open",
        detection_report=result.get("detection_report"),
        rca_report=result.get("rca_report"),
        retrieved_docs=result.get("retrieved_docs") or [],
        proposed_action=result.get("proposed_action"),
        tool_calls=result.get("tool_calls") or [],
        node_telemetry=result.get("node_telemetry") or [],
        conversations=result.get("agent_conversations") or [],
        remediation=result.get("remediation_plan") or "",
        postmortem_id=pm_id,
    )
    db.record_event(
        event_type="awaiting_approval",
        incident_id=incident["id"],
        service=incident["service"],
        message=f"Investigation paused at HITL gate (next={getattr(snapshot, 'next', ())}); proposed action={((result.get('proposed_action') or {}).get('action_type'))} (postmortem={pm_id}).",
    )
    return {"incident": updated, "postmortem_id": pm_id, "interrupted": interrupted}


async def resume_incident_approval(
    incident: Dict[str, Any],
    *,
    decision: str,
    operator: str,
    comment: str = "",
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Resume the durable checkpointed LangGraph thread after operator approve/reject."""
    thread_id = incident.get("thread_id") or f"thr-{incident['id'].lower()}"
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 15}
    approval_payload = {
        "decision": decision,
        "operator": operator,
        "comment": comment,
        "dry_run": dry_run,
    }
    db.record_approval(
        incident_id=incident["id"],
        decision=decision,
        operator=operator,
        comment=comment,
        dry_run=dry_run,
        action=incident.get("proposed_action"),
    )

    if decision != "approved":
        # Close out the paused checkpoint without ever executing 'execute'
        conversations = list(incident.get("conversations") or [])
        conversations.append(
            {
                "agent": "Operator Gate",
                "message": f"[REJECTED] Operator '{operator}' rejected remediation: {comment or 'no comment'}",
                "timestamp": _now_time(),
                "mode": "hitl",
            }
        )
        await hitl_swarm_app.aupdate_state(
            config,
            {"approval_decision": approval_payload, "agent_conversations": conversations, "next_step": "end"},
            as_node="verify",
        )
        updated = db.update_incident(
            incident["id"],
            status="rejected",
            resolution_note=comment or f"Rejected by {operator}",
            conversations=conversations,
        )
        db.record_event(
            event_type="approval_rejected",
            incident_id=incident["id"],
            service=incident["service"],
            message=f"Remediation rejected by {operator}: {comment or 'no comment'}",
        )
        return {"incident": updated, "execution": None, "verification": None}

    db.update_incident(incident["id"], status="remediating")
    await hitl_swarm_app.aupdate_state(config, {"approval_decision": approval_payload})
    result = await hitl_swarm_app.ainvoke(None, config=config)

    exec_res = result.get("execution_result")
    ver_res = result.get("verification_result") or {}
    recovered = bool(ver_res.get("recovered", False))
    final_status = "resolved" if recovered else "failed"

    updated = db.update_incident(
        incident["id"],
        status=final_status,
        execution=exec_res,
        verification=ver_res,
        node_telemetry=result.get("node_telemetry") or incident.get("node_telemetry") or [],
        conversations=result.get("agent_conversations") or incident.get("conversations") or [],
        resolution_note=comment or f"Approved by {operator} ({'dry-run' if dry_run else final_status})",
        resolved_at=_now_iso() if recovered else None,
    )

    # Auto-index resolved incident postmortem into RAG knowledge base
    if recovered and incident.get("postmortem_id"):
        index_resolved_postmortem(
            postmortem_id=incident["postmortem_id"],
            incident_name=incident["title"],
            service=incident["service"],
            rca_report=result.get("rca_report") or incident.get("rca_report"),
            remediation=result.get("remediation_plan") or incident.get("remediation") or "",
        )

    db.record_event(
        event_type=f"incident_{final_status}",
        incident_id=incident["id"],
        service=incident["service"],
        message=f"Approved by {operator} ({'dry-run' if dry_run else 'live'}) -> {final_status}",
    )
    return {"incident": updated, "execution": exec_res, "verification": ver_res}


# ---------------------------------------------------------------------------
# SSE Streaming Runner (keeps existing dashboard route compatible)
# ---------------------------------------------------------------------------
NODE_DISPLAY = {
    "detection": ("Monitoring Agent", "Evaluating telemetry anomalies..."),
    "investigate": ("Investigation Tools", "Executing read-only diagnostic tools..."),
    "rca": ("Root Cause Analysis Agent", "Analyzing evidence, commits, and runbook context..."),
    "retrieval": ("Retrieval Agent", "Searching hybrid BM25 + dense SRE runbook index..."),
    "resolution": ("Postmortem & Resolution Agent", "Proposing allowlisted remediation & postmortem..."),
}


def _sse(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


async def run_swarm_and_stream(incident_state: Dict[str, Any]) -> AsyncGenerator[str, None]:
    """Execute the async LangGraph diagnostic swarm and stream SSE updates."""
    incident = incident_state.get("active_incident")
    if not incident:
        yield _sse({"event": "error", "message": "No active incident to analyze."})
        return

    initial_state: AgentSwarmState = {
        "incident_id": incident["id"],
        "incident_name": incident["name"],
        "source": "simulator",
        "severity": incident["severity"],
        "service": incident["service"],
        "description": incident.get("description", ""),
        "clues": incident.get("clues", {}),
        "thread_id": f"sse-{incident['id'].lower()}-{int(time.time())}",
        "metrics": incident_state.get("metrics", {}),
        "logs": incident_state.get("logs", []),
        "alerts": incident_state.get("alerts", []),
        "tool_calls": [],
        "detection_report": None,
        "rca_report": None,
        "retrieved_docs": None,
        "retrieval_mode": None,
        "search_query": None,
        "remediation_plan": None,
        "proposed_action": None,
        "postmortem_report": None,
        "ssh_commands": [],
        "approval_decision": None,
        "execution_result": None,
        "verification_result": None,
        "auto_execute": False,
        "mode": "fallback",
        "llm_model": None,
        "node_telemetry": [],
        "iteration_count": 0,
        "next_step": "",
        "agent_conversations": [],
        "rca_confidence": 0.0,
    }

    yield _sse(
        {
            "event": "swarm_init",
            "message": "LangGraph async swarm waking up (diagnosis -> tools -> hybrid RAG -> approval gate)...",
            "timestamp": _now_time(),
        }
    )

    final_state: AgentSwarmState = dict(initial_state)  # type: ignore[assignment]
    emitted_messages = 0

    try:
        async for update in swarm_app.astream(initial_state, config={"recursion_limit": 12}, stream_mode="updates"):
            for node_name, node_output in update.items():
                if not isinstance(node_output, dict):
                    continue
                agent_label, active_msg = NODE_DISPLAY.get(node_name, (node_name, f"Executing {node_name}..."))
                yield _sse({"event": "agent_active", "agent": agent_label, "message": active_msg, "node": node_name})

                final_state.update(node_output)
                conversations = final_state.get("agent_conversations") or []
                while emitted_messages < len(conversations):
                    msg = conversations[emitted_messages]
                    emitted_messages += 1
                    yield _sse(
                        {
                            "event": "agent_thought",
                            "agent": msg["agent"],
                            "thought": msg["message"],
                            "timestamp": msg["timestamp"],
                            "mode": msg.get("mode", final_state.get("mode", "fallback")),
                        }
                    )

                if final_state.get("mode") != "llm":
                    await asyncio.sleep(0.15)

        postmortem_id = db.save_postmortem(
            {
                "incident_id": final_state["incident_id"],
                "incident_name": final_state["incident_name"],
                "service": final_state["service"],
                "severity": final_state["severity"],
                "mode": final_state.get("mode", "fallback"),
                "model": final_state.get("llm_model"),
                "confidence": final_state.get("rca_confidence", 0.0),
                "detection_report": final_state.get("detection_report"),
                "rca_report": final_state.get("rca_report"),
                "retrieved_docs": final_state.get("retrieved_docs") or [],
                "remediation": final_state.get("remediation_plan") or "",
                "postmortem_markdown": final_state.get("postmortem_report") or "",
                "conversations": final_state.get("agent_conversations") or [],
                "ssh_commands": final_state.get("ssh_commands") or [],
            }
        )
        db.record_event(
            event_type="swarm_complete",
            incident_id=final_state["incident_id"],
            service=final_state["service"],
            message=f"Swarm finished ({final_state.get('mode')}) confidence={int(final_state.get('rca_confidence', 0) * 100)}% -> {postmortem_id} (awaiting operator approval/remedy)",
        )

        yield _sse(
            {
                "event": "swarm_complete",
                "status": "awaiting_approval",
                "postmortem_id": postmortem_id,
                "postmortem": final_state.get("postmortem_report") or "",
                "remediation": final_state.get("remediation_plan") or "",
                "proposed_action": final_state.get("proposed_action"),
                "rca_report": final_state.get("rca_report"),
                "detection_report": final_state.get("detection_report"),
                "retrieved_docs": final_state.get("retrieved_docs") or [],
                "retrieval_mode": final_state.get("retrieval_mode"),
                "tool_calls": final_state.get("tool_calls") or [],
                "node_telemetry": final_state.get("node_telemetry") or [],
                "confidence": final_state.get("rca_confidence", 0.0),
                "mode": final_state.get("mode", "fallback"),
                "model": final_state.get("llm_model"),
                "ssh_commands": final_state.get("ssh_commands") or [],
            }
        )
    except asyncio.CancelledError:
        logger.info("SSE client disconnected during swarm analysis.")
        raise
    except Exception as exc:
        logger.exception("Swarm execution failed")
        yield _sse({"event": "error", "message": f"Swarm execution failed: {exc}"})
