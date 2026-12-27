from typing import Any, Dict, List, Optional, TypedDict


class AgentSwarmState(TypedDict):
    # Incident Identity & Context
    incident_id: str
    incident_name: str
    source: str  # "simulator" | "alertmanager" | "manual"
    severity: str
    service: str
    description: str
    clues: Dict[str, Any]
    thread_id: str

    # Active System Signals
    metrics: Dict[str, Any]
    logs: List[Dict[str, Any]]
    alerts: List[Dict[str, Any]]

    # Tool-Calling Investigation Evidence
    tool_calls: List[Dict[str, Any]]

    # Agent Analysis Results
    detection_report: Optional[Dict[str, Any]]
    rca_report: Optional[Dict[str, Any]]
    retrieved_docs: Optional[List[Dict[str, Any]]]
    retrieval_mode: Optional[str]
    search_query: Optional[str]
    remediation_plan: Optional[str]
    proposed_action: Optional[Dict[str, Any]]
    postmortem_report: Optional[str]
    ssh_commands: List[str]

    # HITL Approval, Execution & SLO Verification
    approval_decision: Optional[Dict[str, Any]]  # {"decision": "approved"|"rejected", "operator": str, "comment": str, "dry_run": bool}
    execution_result: Optional[Dict[str, Any]]
    verification_result: Optional[Dict[str, Any]]
    auto_execute: bool

    # Real Execution Telemetry (never fabricated)
    mode: str  # "llm" or "fallback"
    llm_model: Optional[str]
    node_telemetry: List[Dict[str, Any]]
    iteration_count: int

    # Swarm Graph Control Flow
    next_step: str
    agent_conversations: List[Dict[str, Any]]
    rca_confidence: float
