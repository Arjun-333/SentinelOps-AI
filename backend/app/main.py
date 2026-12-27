import re
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app import db
from app.agents.graph import (
    resume_incident_approval,
    run_swarm_and_stream,
    start_incident_investigation,
)
from app.agents.llm import get_embeddings_client, get_llm_client
from app.auth import require_operator, verify_webhook_secret
from app.config import Config
from app.executor import get_allowlist_summary
from app.rag.hybrid import search_runbooks
from app.schemas import (
    AlertmanagerWebhookPayload,
    ApprovalDecisionRequest,
    CustomIncidentCreate,
    ManualIncidentCreate,
    RagSearchRequest,
    RunbookCreate,
    TriggerIncidentRequest,
)
from app.simulator.engine import SimulatorEngine
from assistant import router as assistant_router

simulator = SimulatorEngine()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db(Config.RUNBOOKS_PATH)
    simulator.load_custom_scenarios(db.list_custom_incidents())
    yield


app = FastAPI(
    title="SentinelOps AI - Autonomous SRE Incident Response Backend",
    description=(
        "Async LangGraph SRE backend with structured LLM outputs, real read-only diagnostic tools, "
        "hybrid BM25+dense RRF RAG, durable SQLite checkpointing, HITL approval gates, allowlisted "
        "remediation execution, and Alertmanager webhook ingestion."
    ),
    version="3.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=Config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(assistant_router)


@app.get("/")
async def root():
    return {
        "status": "online",
        "system": "SentinelOps AI Multi-Agent Core",
        "version": "3.0.0",
        "incidents_available": len(simulator.scenarios),
        "active_queue_count": len(db.list_incidents(limit=200)),
    }


@app.get("/api/health")
async def health():
    _, model_name = get_llm_client()
    _, emb_model = get_embeddings_client()
    return {
        "status": "ok",
        "version": "3.0.0",
        "db_path": str(db.get_db_path()),
        "runbooks_count": len(db.list_runbooks()),
        "custom_incidents_count": len(db.list_custom_incidents()),
        "postmortems_count": len(db.list_postmortems(limit=500)),
        "incidents_queue_count": len(db.list_incidents(limit=500)),
        "llm_configured": model_name is not None,
        "llm_model": model_name,
        "llm_provider": Config.LLM_PROVIDER,
        "embeddings_configured": emb_model is not None,
        "embedding_model": emb_model,
        "auth_enforced": bool(Config.API_KEY) or Config.REQUIRE_AUTH,
        "prometheus_url": Config.PROMETHEUS_URL,
        "demo_service_url": Config.DEMO_SERVICE_URL,
    }


# ---------------------------------------------------------------------------
# Phase 2 & 3: Real Alertmanager Webhook, Multi-Incident Queue & HITL Flow
# ---------------------------------------------------------------------------
@app.post("/api/webhooks/alertmanager", dependencies=[Depends(verify_webhook_secret)])
async def alertmanager_webhook(payload: AlertmanagerWebhookPayload):
    processed: List[Dict[str, Any]] = []
    for alert in payload.alerts:
        labels = dict(alert.labels or {})
        annotations = dict(alert.annotations or {})
        alertname = labels.get("alertname", "UnnamedAlert")
        service = labels.get("service") or labels.get("job") or "unknown-service"
        severity = labels.get("severity", "HIGH").upper()
        if severity not in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            severity = "HIGH"
        description = annotations.get("description") or annotations.get("summary") or f"Alert {alertname} on {service}"
        fp = alert.fingerprint or db.make_fingerprint(service, alertname, labels)

        if alert.status == "resolved":
            resolved = db.resolve_by_fingerprint(fp, note="Resolved by Alertmanager webhook.")
            if resolved:
                db.record_event(
                    event_type="alertmanager_resolved",
                    incident_id=resolved["id"],
                    service=service,
                    message=f"Alertmanager resolved {alertname} ({fp[:8]}).",
                )
            processed.append({"action": "resolved" if resolved else "ignored", "fingerprint": fp, "incident_id": resolved["id"] if resolved else None})
            continue

        inc, created = db.ingest_incident(
            source="alertmanager",
            title=alertname,
            service=service,
            severity=severity,
            description=description,
            fingerprint=fp,
            labels=labels,
            annotations=annotations,
        )
        db.record_event(
            event_type="alertmanager_firing" if created else "alert_deduplicated",
            incident_id=inc["id"],
            service=service,
            message=(
                f"Created incident {inc['id']} from Alertmanager alert '{alertname}'."
                if created
                else f"Deduplicated repeat alert '{alertname}' onto {inc['id']} (count={inc['alert_count']})."
            ),
        )
        processed.append(
            {
                "action": "created" if created else "deduplicated",
                "incident_id": inc["id"],
                "alert_count": inc["alert_count"],
                "status": inc["status"],
                "fingerprint": fp,
            }
        )

    return {"received": len(payload.alerts), "results": processed}


@app.post("/api/incidents/active", status_code=201)
async def create_manual_incident(payload: ManualIncidentCreate, operator: str = Depends(require_operator)):
    inc, created = db.ingest_incident(
        source="manual",
        title=payload.title.strip(),
        service=payload.service.strip(),
        severity=payload.severity,
        description=payload.description.strip(),
        labels=payload.labels,
        metrics=payload.metrics,
        logs=payload.logs,
    )
    db.record_event(
        event_type="manual_incident_created" if created else "alert_deduplicated",
        incident_id=inc["id"],
        service=inc["service"],
        message=f"Operator ({operator}) logged '{inc['title']}'.",
    )
    return {"created": created, "incident": inc}


@app.get("/api/incidents/active")
async def list_incident_queue(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return db.list_incidents(status=status, limit=limit)


@app.get("/api/incidents/active/{incident_id}")
async def get_incident_detail(incident_id: str):
    inc = db.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")
    return inc


@app.post("/api/incidents/active/{incident_id}/investigate")
async def investigate_incident(incident_id: str, _operator: str = Depends(require_operator)):
    inc = db.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")
    if inc["status"] in ("resolved", "rejected"):
        raise HTTPException(status_code=409, detail=f"Incident '{incident_id}' is already terminal ({inc['status']}).")
    if inc["status"] == "awaiting_approval":
        return {"incident": inc, "postmortem_id": inc.get("postmortem_id"), "interrupted": True, "already_paused": True}

    result = await start_incident_investigation(inc)
    return result


@app.post("/api/incidents/active/{incident_id}/approve")
async def approve_incident_remediation(
    incident_id: str,
    payload: ApprovalDecisionRequest,
    caller: str = Depends(require_operator),
):
    inc = db.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")
    if inc["status"] != "awaiting_approval":
        raise HTTPException(
            status_code=409,
            detail=f"Incident '{incident_id}' is in status '{inc['status']}', expected 'awaiting_approval'.",
        )
    operator_name = payload.operator.strip() if payload.operator and payload.operator.strip() else caller
    return await resume_incident_approval(
        inc,
        decision="approved",
        operator=operator_name,
        comment=payload.comment.strip(),
        dry_run=payload.dry_run,
    )


@app.post("/api/incidents/active/{incident_id}/reject")
async def reject_incident_remediation(
    incident_id: str,
    payload: ApprovalDecisionRequest,
    caller: str = Depends(require_operator),
):
    inc = db.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found.")
    if inc["status"] != "awaiting_approval":
        raise HTTPException(
            status_code=409,
            detail=f"Incident '{incident_id}' is in status '{inc['status']}', expected 'awaiting_approval'.",
        )
    operator_name = payload.operator.strip() if payload.operator and payload.operator.strip() else caller
    return await resume_incident_approval(
        inc,
        decision="rejected",
        operator=operator_name,
        comment=payload.comment.strip(),
        dry_run=False,
    )


@app.get("/api/runs/metrics")
async def get_agent_metrics():
    return db.get_agent_run_metrics()


@app.get("/api/executor/allowlist")
async def executor_allowlist():
    return get_allowlist_summary()


# ---------------------------------------------------------------------------
# Existing Simulator & Dashboard Routes (kept 100% compatible)
# ---------------------------------------------------------------------------
@app.get("/api/incidents")
async def list_scenarios():
    return simulator.list_scenarios()


@app.post("/api/incidents", status_code=201)
async def create_custom_incident(payload: CustomIncidentCreate, _operator: str = Depends(require_operator)):
    incident_id = re.sub(r"[^A-Z0-9_]", "_", payload.id.upper()).strip("_")
    if not incident_id:
        raise HTTPException(status_code=400, detail="Incident ID must contain alphanumeric characters.")

    scenario: Dict[str, Any] = {
        "id": incident_id,
        "name": payload.name.strip(),
        "severity": payload.severity,
        "service": payload.service.strip(),
        "description": payload.description.strip(),
        "clues": {
            "recent_deployments": [
                {
                    "version": "v1.0.0-custom",
                    "deployed_at": "1 minute ago",
                    "service": payload.service.strip(),
                    "commit_id": "custom1",
                    "author": "Dashboard User",
                    "message": f"Custom incident scenario registered for {payload.service.strip()}.",
                    "diff": "",
                }
            ],
            "container_health": {
                "status": "Degraded",
                "restart_count": 1,
                "cpu_limit": "2000m",
                "memory_limit": "512Mi",
            },
        },
        "metric_behavior": {
            "cpu": {"base": 15.0, "anomalous": 88.0, "type": "spike"},
            "memory": {"base": 150.0, "anomalous": 460.0, "type": "growth"},
            "db_connections": {"base": 8.0, "anomalous": 95.0, "type": "spike"},
            "latency": {"base": 20.0, "anomalous": 1800.0, "type": "spike"},
            "error_rate": {"base": 0.0, "anomalous": 95.0, "type": "spike"},
        },
        "log_sequences": [line.strip() for line in payload.logs if line.strip()]
        or [
            f"[INFO] Initializing custom diagnostic session for {payload.service.strip()}.",
            f"[WARN] Cluster metrics exceeding warning bounds on {payload.service.strip()}.",
            f"[ERROR] Service {payload.service.strip()} reported unhandled failure: {payload.name.strip()}.",
        ],
        "remediation_docs": f"Dynamic incident registered for {payload.service.strip()}. Verify logs and rollback recent changes.",
    }

    db.upsert_custom_incident(scenario)
    simulator.register_custom_scenario(scenario)
    db.record_event(
        event_type="incident_registered",
        incident_id=incident_id,
        service=scenario["service"],
        message=f"Custom incident '{scenario['name']}' registered.",
    )
    return {"status": "registered", "incident_id": incident_id, "incident": scenario}


@app.delete("/api/incidents/{incident_id}")
async def delete_custom_incident(incident_id: str, _operator: str = Depends(require_operator)):
    if incident_id in simulator.builtin_ids:
        raise HTTPException(status_code=400, detail="Built-in incident scenarios cannot be deleted.")
    deleted_db = db.delete_custom_incident(incident_id)
    deleted_mem = simulator.remove_custom_scenario(incident_id)
    if not deleted_db and not deleted_mem:
        raise HTTPException(status_code=404, detail=f"Custom incident '{incident_id}' not found.")
    db.record_event(
        event_type="incident_deleted",
        incident_id=incident_id,
        message=f"Custom incident '{incident_id}' deleted.",
    )
    return {"status": "deleted", "incident_id": incident_id}


@app.get("/api/simulator/status")
async def get_simulator_status():
    return simulator.get_current_state()


@app.post("/api/simulator/trigger")
async def trigger_incident(payload: TriggerIncidentRequest):
    success = simulator.trigger_incident(payload.incident_id)
    if not success:
        raise HTTPException(
            status_code=404,
            detail=f"Incident scenario '{payload.incident_id}' not found",
        )
    scenario = simulator.scenarios[payload.incident_id]
    db.record_event(
        event_type="incident_triggered",
        incident_id=payload.incident_id,
        service=scenario["service"],
        message=f"Triggered '{scenario['name']}' ({scenario['severity']}).",
    )
    return {
        "status": "triggered",
        "incident_id": payload.incident_id,
        "state": simulator.get_current_state(),
    }


@app.post("/api/simulator/resolve")
async def resolve_incident():
    active_id = simulator.active_incident_id
    service = simulator.scenarios[active_id]["service"] if active_id in simulator.scenarios else None
    had_active = active_id is not None
    success = simulator.resolve_incident()

    if success:
        db.record_event(
            event_type="incident_resolved",
            incident_id=active_id,
            service=service,
            message=f"Incident '{active_id}' resolved and service restored.",
        )

    return {
        "status": "resolved" if success else "no_active_incident",
        "had_active": had_active,
        "state": simulator.get_current_state(),
    }


@app.get("/api/swarm/analyze")
async def stream_swarm_analysis():
    state = simulator.get_current_state()
    if not state["active_incident"]:
        raise HTTPException(
            status_code=400,
            detail="Cannot execute analysis swarm. No simulated incident is active. Please trigger an incident first.",
        )

    return StreamingResponse(
        run_swarm_and_stream(state),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/runbooks")
async def get_runbooks():
    return db.list_runbooks()


@app.post("/api/runbooks")
async def add_runbook(payload: RunbookCreate, _operator: str = Depends(require_operator)):
    raw_tags = payload.tags
    if isinstance(raw_tags, str):
        tags: List[str] = [t.strip() for t in raw_tags.split(",") if t.strip()]
    else:
        tags = [t.strip() for t in raw_tags if t.strip()]

    return db.upsert_runbook(
        runbook_id=payload.id.strip(),
        title=payload.title.strip(),
        category=payload.category.strip(),
        tags=tags,
        content=payload.content.strip(),
    )


@app.delete("/api/runbooks/{runbook_id}")
async def delete_runbook(runbook_id: str, _operator: str = Depends(require_operator)):
    remaining = db.delete_runbook(runbook_id)
    if remaining is None:
        raise HTTPException(status_code=404, detail=f"Runbook with ID '{runbook_id}' not found")
    return {"status": "deleted", "id": runbook_id, "runbooks": remaining}


@app.post("/api/rag/search")
async def rag_search(payload: RagSearchRequest):
    results, effective_mode = search_runbooks(payload.query, k=payload.k, mode=payload.mode)
    return [{"score": float(score), "mode": effective_mode, "doc": doc} for score, doc in results]


@app.get("/api/postmortems")
async def get_postmortems(limit: int = 50):
    return db.list_postmortems(limit=min(max(limit, 1), 200))


@app.get("/api/postmortems/{postmortem_id}")
async def get_postmortem_detail(postmortem_id: str):
    pm = db.get_postmortem(postmortem_id)
    if not pm:
        raise HTTPException(status_code=404, detail=f"Postmortem '{postmortem_id}' not found")
    return pm


@app.delete("/api/postmortems/{postmortem_id}")
async def delete_postmortem(postmortem_id: str, _operator: str = Depends(require_operator)):
    if not db.delete_postmortem(postmortem_id):
        raise HTTPException(status_code=404, detail=f"Postmortem '{postmortem_id}' not found")
    return {"status": "deleted", "id": postmortem_id}


@app.get("/api/events")
async def get_events(limit: int = 100):
    return db.list_events(limit=min(max(limit, 1), 500))
