from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

SeverityLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
RagMode = Literal["hybrid", "bm25", "tfidf", "dense"]


class TriggerIncidentRequest(BaseModel):
    incident_id: str = Field(..., min_length=1, max_length=100)


class CustomIncidentCreate(BaseModel):
    id: str = Field(..., min_length=2, max_length=80)
    name: str = Field(..., min_length=2, max_length=120)
    severity: SeverityLevel = "CRITICAL"
    service: str = Field(..., min_length=2, max_length=80)
    description: str = Field(default="", max_length=1000)
    logs: List[str] = Field(default_factory=list)


class RunbookCreate(BaseModel):
    id: str = Field(..., min_length=2, max_length=80)
    title: str = Field(..., min_length=2, max_length=200)
    category: str = Field(default="Runbook", min_length=1, max_length=60)
    tags: List[str] | str = Field(default_factory=list)
    content: str = Field(..., min_length=5, max_length=10000)


class RagSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    k: int = Field(default=3, ge=1, le=20)
    mode: RagMode = "hybrid"


class AssistantInterpretRequest(BaseModel):
    transcript: str = Field(..., min_length=1, max_length=1000)
    active_incident_id: Optional[str] = None
    available_incidents: Optional[List[str]] = None


class AssistantQueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    active_incident: Optional[Dict[str, Any]] = None
    metrics_summary: Optional[Dict[str, Any]] = None


class PostmortemSummary(BaseModel):
    id: str
    incident_id: str
    incident_name: str
    service: str
    severity: str
    mode: str
    model: Optional[str] = None
    confidence: float
    created_at: str


# ---------------------------------------------------------------------------
# Alertmanager Webhook & Multi-Incident HITL Schemas
# ---------------------------------------------------------------------------
class AlertmanagerAlert(BaseModel):
    status: Literal["firing", "resolved"] = "firing"
    labels: Dict[str, str] = Field(default_factory=dict)
    annotations: Dict[str, str] = Field(default_factory=dict)
    fingerprint: Optional[str] = None
    startsAt: Optional[str] = None
    endsAt: Optional[str] = None
    generatorURL: Optional[str] = None


class AlertmanagerWebhookPayload(BaseModel):
    version: Optional[str] = "4"
    status: Optional[str] = "firing"
    receiver: Optional[str] = None
    alerts: List[AlertmanagerAlert] = Field(default_factory=list)


class ManualIncidentCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    service: str = Field(..., min_length=2, max_length=100)
    severity: SeverityLevel = "HIGH"
    description: str = Field(default="", max_length=2000)
    labels: Dict[str, str] = Field(default_factory=dict)
    logs: List[Dict[str, Any]] = Field(default_factory=list)
    metrics: Dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionRequest(BaseModel):
    comment: str = Field(default="", max_length=1000)
    operator: Optional[str] = Field(default=None, max_length=100)
    dry_run: bool = False
