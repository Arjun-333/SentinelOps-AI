import json
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from app.agents.llm import extract_text, get_llm_client
from app.schemas import AssistantInterpretRequest, AssistantQueryRequest
from app.simulator.incidents import INCIDENT_SCENARIOS

router = APIRouter(prefix="/assistant", tags=["assistant"])

COMMAND_WHITELIST = {
    "inject_crash": {"fn": "trigger_incident", "params": ["incident_id"]},
    "deploy_swarm": {"fn": "trigger_swarm", "params": []},
    "resolve_incident": {"fn": "resolve_incident", "params": []},
    "status_report": {"fn": "fetch_status", "params": []},
}


def parse_intent(response_text: str) -> Dict[str, Any]:
    text = response_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"intent": "unknown", "params": {}}
    except Exception:
        return {"intent": "unknown", "params": {}}


def heuristic_interpret(transcript: str, available_incidents: Optional[List[str]] = None) -> Dict[str, Any]:
    t = transcript.lower().strip()
    valid_ids = available_incidents or list(INCIDENT_SCENARIOS.keys())

    if any(k in t for k in ("inject", "trigger", "crash", "simulate", "outage", "fault", "crush", "tigger")):
        incident_id = "DB_CONNECTION_EXHAUSTION"
        if any(k in t for k in ("memory", "leak", "auth", "oom")):
            incident_id = "AUTH_SERVICE_MEMORY_LEAK"
        elif any(k in t for k in ("gateway", "timeout", "nginx", "dns")):
            incident_id = "API_GATEWAY_TIMEOUT"
        elif any(k in t for k in ("env", "config", "missing", "redis")):
            incident_id = "MISSING_ENV_CONFIG"
        elif any(k in t for k in ("disk", "space", "logger", "log")):
            incident_id = "DISK_SPACE_EXHAUSTION_LOGGER"
        for candidate in valid_ids:
            if candidate.lower().replace("_", " ") in t or candidate.lower() in t:
                incident_id = candidate
                break
        return {"intent": "inject_crash", "params": {"incident_id": incident_id}, "mode": "fallback"}

    if any(k in t for k in ("deploy", "swarm", "analyze", "inspect", "diagnostic", "debug", "storm")):
        return {"intent": "deploy_swarm", "params": {}, "mode": "fallback"}

    if any(k in t for k in ("resolve", "remedy", "rollback", "restart", "fix", "recover", "clear", "reboot")):
        return {"intent": "resolve_incident", "params": {}, "mode": "fallback"}

    if any(k in t for k in ("status", "report", "brief", "explain", "update", "detail")):
        return {"intent": "status_report", "params": {}, "mode": "fallback"}

    return {"intent": "unknown", "params": {}, "mode": "fallback"}


@router.post("/interpret")
async def interpret(payload: AssistantInterpretRequest):
    allowed_incidents = payload.available_incidents or list(INCIDENT_SCENARIOS.keys())
    llm, model_name = get_llm_client()
    if llm:
        try:
            prompt = (
                "You are an SRE voice command parser. Return ONLY a JSON object with keys 'intent' and 'params'.\n"
                f"Allowed intents: {list(COMMAND_WHITELIST.keys()) + ['unknown']}\n"
                f"Allowed incident_id values for inject_crash: {allowed_incidents}\n"
                f"Active incident currently running: {payload.active_incident_id or 'none'}\n"
                f"Voice transcript: {json.dumps(payload.transcript)}"
            )
            response = await llm.ainvoke(prompt)
            parsed = parse_intent(extract_text(response.content))
            intent = parsed.get("intent")
            if intent in COMMAND_WHITELIST:
                params = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
                return {"intent": intent, "params": params, "mode": "llm", "model": model_name}
            if intent == "unknown":
                return {"intent": "unknown", "params": {}, "mode": "llm", "model": model_name}
        except Exception:
            pass

    return heuristic_interpret(payload.transcript, allowed_incidents)


@router.post("/query")
async def query(payload: AssistantQueryRequest):
    question = payload.question
    llm, model_name = get_llm_client()
    if llm:
        try:
            context = ""
            if payload.active_incident:
                context += f"\nActive incident: {json.dumps({'id': payload.active_incident.get('id'), 'name': payload.active_incident.get('name'), 'service': payload.active_incident.get('service'), 'severity': payload.active_incident.get('severity')})}"
            if payload.metrics_summary:
                context += f"\nCurrent metrics summary: {json.dumps(payload.metrics_summary)}"
            prompt = (
                "You are Sentinel, a concise SRE command-center assistant. "
                "Answer in 1-3 plain sentences without markdown symbols or secrets."
                f"{context}\nQuestion: {question}"
            )
            response = await llm.ainvoke(prompt)
            return {"answer": extract_text(response.content).strip(), "mode": "llm", "model": model_name}
        except Exception:
            pass

    q = question.lower()
    if "your name" in q or "who are you" in q:
        answer = "I am Sentinel, your Site Reliability Swarm coordinator."
    elif any(k in q for k in ("hello", "hi", "hey")):
        answer = "Hello. Operations uplink is nominal. How can I assist with the cluster today?"
    elif any(k in q for k in ("shut you up", "quiet", "silence", "mute")):
        answer = "Click the speaker icon in the SRE Voice panel to mute speech synthesis."
    elif "arjun" in q:
        answer = "Arjun R is the creator of the SentinelOps AI platform."
    elif payload.active_incident and any(k in q for k in ("what", "incident", "wrong", "happening", "status")):
        inc = payload.active_incident
        answer = f"Active {inc.get('severity', 'CRITICAL')} incident: {inc.get('name')} on {inc.get('service')}."
    else:
        answer = "Voice instruction logged. SRE command center is standing by."
    return {"answer": answer, "mode": "fallback"}
