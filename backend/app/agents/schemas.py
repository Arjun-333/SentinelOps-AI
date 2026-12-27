from typing import List, Literal, Optional
from pydantic import BaseModel, Field

Severity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ActionType = Literal[
    "reset_demo_fault",
    "restart_container",
    "manual_review",
]


class DetectionOutput(BaseModel):
    service: str = Field(..., description="Affected microservice name.")
    severity: Severity = Field(..., description="Incident severity classification.")
    trigger_reason: str = Field(..., description="Concise reason the alert fired.")
    classification: str = Field(..., description="Short failure category label.")
    thoughts: str = Field(..., description="2-3 sentence SRE reasoning summary.")


class RCAOutput(BaseModel):
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score in [0, 1].")
    probable_cause: str = Field(..., description="Concise root cause statement.")
    affected_files: List[str] = Field(default_factory=list, description="Likely files involved.")
    triggering_commit: str = Field(default="unknown", description="Suspected commit SHA/author.")
    technical_details: str = Field(..., description="Evidence-backed technical explanation.")
    citations: List[str] = Field(
        default_factory=list,
        description="IDs of runbooks, metrics, or log lines supporting this diagnosis.",
    )
    search_query: str = Field(default="", description="Short keyword query for runbook retrieval.")
    thoughts: str = Field(..., description="2-4 sentence technical reasoning summary.")


class RemediationAction(BaseModel):
    action_type: ActionType = Field(
        ...,
        description="Allowlisted action type only. Never emit arbitrary shell commands.",
    )
    target: str = Field(
        ...,
        description="Target service or allowlisted Docker container name.",
    )
    rationale: str = Field(..., description="Why this action mitigates the root cause.")
    expected_outcome: str = Field(
        ...,
        description="Observable SLO condition expected after execution.",
    )
    rollback_plan: str = Field(
        default="Escalate to on-call engineer for manual rollback if SLO verification fails.",
        description="Fallback if post-action verification does not pass.",
    )


class ResolutionOutput(BaseModel):
    remediation_plan: str = Field(..., description="Numbered remediation steps.")
    postmortem_report: str = Field(
        ...,
        description="Complete Markdown postmortem with metadata table, RCA, citations, and prevention.",
    )
    proposed_action: RemediationAction = Field(
        ...,
        description="Single structured allowlisted action requiring operator approval.",
    )
    ssh_commands: List[str] = Field(
        default_factory=list,
        description="Display-only illustrative diagnostic/remediation commands for operator review.",
    )


class NodeTelemetry(BaseModel):
    node_name: str
    mode: Literal["llm", "fallback", "rag-hybrid", "tool"]
    model: Optional[str] = None
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    est_cost_usd: float = 0.0
    status: Literal["ok", "error"] = "ok"
    error: Optional[str] = None
