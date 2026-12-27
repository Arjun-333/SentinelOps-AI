import random
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from app.simulator.incidents import INCIDENT_SCENARIOS


class SimulatorEngine:
    def __init__(self):
        self.scenarios: Dict[str, Dict[str, Any]] = {k: dict(v) for k, v in INCIDENT_SCENARIOS.items()}
        self.builtin_ids: Set[str] = set(INCIDENT_SCENARIOS.keys())
        self.active_incident_id: Optional[str] = None
        self.incident_start_time: Optional[float] = None
        self.emitted_incident_log_indices: Set[int] = set()
        self.log_history: List[Dict[str, Any]] = []
        self.last_healthy_tick: float = time.time()
        self.base_services = [
            "api-gateway",
            "payment-service",
            "auth-service",
            "notification-service",
            "audit-logger-service",
        ]

        # Prepopulate healthy log history
        self._generate_healthy_logs(count=20)

    def load_custom_scenarios(self, custom_scenarios: Dict[str, Dict[str, Any]]) -> None:
        for incident_id, payload in custom_scenarios.items():
            self.scenarios[incident_id] = payload

    def register_custom_scenario(self, scenario: Dict[str, Any]) -> None:
        self.scenarios[scenario["id"]] = scenario

    def remove_custom_scenario(self, incident_id: str) -> bool:
        if incident_id in self.builtin_ids or incident_id not in self.scenarios:
            return False
        del self.scenarios[incident_id]
        if self.active_incident_id == incident_id:
            self.resolve_incident()
        return True

    def list_scenarios(self) -> List[Dict[str, Any]]:
        return [
            {
                "id": key,
                "name": val["name"],
                "severity": val["severity"],
                "service": val["service"],
                "description": val["description"],
                "is_custom": key not in self.builtin_ids,
            }
            for key, val in self.scenarios.items()
        ]

    @property
    def services(self) -> List[str]:
        all_services = list(self.base_services)
        for scenario in self.scenarios.values():
            svc = scenario.get("service")
            if svc and svc not in all_services:
                all_services.append(svc)
        return all_services

    def trigger_incident(self, incident_id: str) -> bool:
        if incident_id not in self.scenarios:
            return False
        self.active_incident_id = incident_id
        self.incident_start_time = time.time()
        self.emitted_incident_log_indices = set()
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.log_history.append(
            {
                "timestamp": now_str,
                "level": "WARN",
                "service": "kube-scheduler",
                "message": f"Simulating incident: {self.scenarios[incident_id]['name']} triggered by SRE admin.",
            }
        )
        return True

    def resolve_incident(self) -> bool:
        if not self.active_incident_id:
            return False

        incident = self.scenarios.get(self.active_incident_id)
        service = incident["service"] if incident else "unknown"
        self.active_incident_id = None
        self.incident_start_time = None
        self.emitted_incident_log_indices = set()

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.log_history.append(
            {
                "timestamp": now_str,
                "level": "INFO",
                "service": "kube-scheduler",
                "message": f"Remediation action executed. Service {service} restarted. Metrics returning to healthy baselines.",
            }
        )
        self._generate_healthy_logs(count=5)
        return True

    def _generate_healthy_logs(self, count: int = 5) -> None:
        healthy_messages = [
            ("api-gateway", "INFO", "GET /api/v1/health - 200 OK (8ms)"),
            ("api-gateway", "INFO", "POST /api/v1/auth/validate - 200 OK (22ms)"),
            ("auth-service", "INFO", "Verified session token token_jwt_832147. Expiration check completed."),
            ("payment-service", "INFO", "HikariPool-1 - Connection pool status: active=2, idle=8, total=10"),
            ("payment-service", "INFO", "Processed payment request txn_214589. Status: SUCCESS"),
            ("notification-service", "INFO", "SMTP connection pool established. Latency: 12ms"),
            ("notification-service", "INFO", "Dispatched transactional email notification to user_281a."),
            ("audit-logger-service", "INFO", "Persisted transaction event record log_92147."),
            ("audit-logger-service", "INFO", "Flushing buffer to audit database. 3 records processed."),
        ]

        base_time = time.time() - (count * 3)
        for i in range(count):
            service, level, msg = random.choice(healthy_messages)
            log_time = base_time + (i * 3)
            time_str = datetime.fromtimestamp(log_time, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.log_history.append(
                {
                    "timestamp": time_str,
                    "level": level,
                    "service": service,
                    "message": msg,
                }
            )

    def get_current_state(self) -> Dict[str, Any]:
        now = time.time()
        elapsed = 0.0
        if self.active_incident_id and self.incident_start_time:
            elapsed = now - self.incident_start_time

        metrics = {s: self._get_service_metrics(s, elapsed) for s in self.services}
        alerts = self._get_active_alerts(elapsed)
        logs = self._get_live_logs(elapsed)

        return {
            "active_incident": self.scenarios.get(self.active_incident_id) if self.active_incident_id else None,
            "elapsed_seconds": int(elapsed) if self.active_incident_id else 0,
            "metrics": metrics,
            "alerts": alerts,
            "logs": logs[-100:],
        }

    def _get_service_metrics(self, service: str, elapsed: float) -> Dict[str, float]:
        base_metrics = {
            "cpu": round(10.0 + random.uniform(-2, 2), 2),
            "memory": round(80.0 + random.uniform(-5, 5), 2),
            "db_connections": float(2 + random.randint(0, 2)),
            "latency": round(15.0 + random.uniform(-3, 3), 2),
            "error_rate": 0.0,
        }

        if service == "payment-service":
            base_metrics["memory"] = round(180.0 + random.uniform(-10, 10), 2)
            base_metrics["db_connections"] = float(8 + random.randint(-2, 2))
            base_metrics["latency"] = round(45.0 + random.uniform(-5, 5), 2)
        elif service == "auth-service":
            base_metrics["memory"] = round(120.0 + random.uniform(-8, 8), 2)
            base_metrics["latency"] = round(25.0 + random.uniform(-4, 4), 2)
        elif service == "audit-logger-service":
            base_metrics["memory"] = round(90.0 + random.uniform(-5, 5), 2)
            base_metrics["latency"] = round(30.0 + random.uniform(-5, 5), 2)

        if not self.active_incident_id:
            return base_metrics

        incident = self.scenarios[self.active_incident_id]

        # Downstream cascading effect: API Gateway degrades when payment-service DB pool stalls
        if service == "api-gateway" and incident["id"] == "DB_CONNECTION_EXHAUSTION" and elapsed > 10:
            base_metrics["latency"] = round(min(15000.0, 15.0 + (elapsed - 10) * 1500), 2)
            base_metrics["error_rate"] = round(min(98.0, (elapsed - 10) * 10), 2)
            return base_metrics

        if incident["service"] != service:
            return base_metrics

        behaviors = incident.get("metric_behavior", {})
        for metric_key, behavior in behaviors.items():
            base = float(behavior["base"])
            target = float(behavior["anomalous"])
            b_type = behavior["type"]

            if b_type == "stable":
                val = target + random.uniform(-2, 2)
            elif b_type == "spike":
                factor = min(1.0, elapsed / 15.0)
                val = base + (target - base) * factor
            elif b_type == "growth":
                factor = min(1.0, elapsed / 40.0)
                val = base + (target - base) * factor
            else:
                val = base

            if metric_key == "db_connections":
                base_metrics[metric_key] = float(max(0, round(val)))
            else:
                jitter = random.uniform(-abs(val) * 0.05, abs(val) * 0.05) if val else 0.0
                base_metrics[metric_key] = max(0.0, round(val + jitter, 2))

        return base_metrics

    def _get_active_alerts(self, elapsed: float) -> List[Dict[str, Any]]:
        if not self.active_incident_id or self.incident_start_time is None:
            return []

        incident = self.scenarios[self.active_incident_id]
        severity = incident["severity"]
        service = incident["service"]

        alert_specs = {
            "DB_CONNECTION_EXHAUSTION": (8, "ALERT_DB_POOL_EXHAUSTED", "DatabaseConnectionPoolExhausted", "Payment service database connection usage has reached 100% capacity."),
            "AUTH_SERVICE_MEMORY_LEAK": (8, "ALERT_CONTAINER_MEMORY_CRITICAL", "ContainerMemoryUsageCritical", "Auth service container memory is exceeding 95% threshold of cgroup limits."),
            "API_GATEWAY_TIMEOUT": (8, "ALERT_NGINX_5XX_RATE_HIGH", "NginxGatewayErrorRateSpike", "API Gateway upstream error rate exceeded 90% in the last 1 minute."),
            "MISSING_ENV_CONFIG": (5, "ALERT_KUBE_POD_CRASH_LOOPING", "KubernetesPodCrashLooping", "Notification service container keeps exiting immediately with status 1."),
            "DISK_SPACE_EXHAUSTION_LOGGER": (10, "ALERT_NODE_DISK_FULL", "KubeNodeDiskPressure", "Node disk usage is at 99.8%. Write errors reported."),
        }

        if incident["id"] in alert_specs:
            delay, alert_id, name, desc = alert_specs[incident["id"]]
            if elapsed > delay:
                return [
                    {
                        "id": alert_id,
                        "name": name,
                        "severity": severity,
                        "service": service,
                        "description": desc,
                        "triggered_at": datetime.fromtimestamp(self.incident_start_time + delay, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                ]
            return []

        # Custom incident alert after 3 seconds
        if elapsed > 3:
            return [
                {
                    "id": f"ALERT_{incident['id']}",
                    "name": f"CustomAlert_{incident['id']}",
                    "severity": severity,
                    "service": service,
                    "description": incident.get("description") or f"Custom fault active on {service}.",
                    "triggered_at": datetime.fromtimestamp(self.incident_start_time + 3, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            ]
        return []

    def _get_live_logs(self, elapsed: float) -> List[Dict[str, Any]]:
        if len(self.log_history) > 300:
            self.log_history = self.log_history[-150:]

        now = time.time()
        if now - self.last_healthy_tick > 3.0:
            self._generate_healthy_logs(count=1)
            self.last_healthy_tick = now

        if not self.active_incident_id or self.incident_start_time is None:
            return self.log_history

        incident = self.scenarios[self.active_incident_id]
        logs = incident.get("log_sequences", [])

        for idx, log_line in enumerate(logs):
            if idx in self.emitted_incident_log_indices:
                continue
            trigger_delay = idx * 3.0
            if elapsed >= trigger_delay:
                log_time = self.incident_start_time + trigger_delay
                time_str = datetime.fromtimestamp(log_time, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                try:
                    parts = log_line.split(" - ")
                    header = parts[0]
                    content = " - ".join(parts[1:])
                    level = header.split("]")[0].replace("[", "").strip()
                    service_part = content.split(": ")
                    service = service_part[0].strip()
                    message = ": ".join(service_part[1:]).strip()
                    if not service or not message:
                        raise ValueError("unstructured log")
                except Exception:
                    level = "ERROR"
                    if log_line.startswith("[") and "]" in log_line:
                        level = log_line.split("]")[0].replace("[", "").strip()
                    service = incident["service"]
                    message = log_line

                self.log_history.append(
                    {
                        "timestamp": time_str,
                        "level": level,
                        "service": service,
                        "message": message,
                    }
                )
                self.emitted_incident_log_indices.add(idx)

        return self.log_history
