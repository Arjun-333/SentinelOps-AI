import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

import httpx

from app.agents.tools import exec_check_demo_health, exec_query_prometheus
from app.config import Config

ALLOWED_ACTIONS = ("reset_demo_fault", "restart_container", "manual_review")


def get_allowlist_summary() -> Dict[str, Any]:
    return {
        "allowed_actions": list(ALLOWED_ACTIONS),
        "allowlisted_docker_containers": list(Config.ALLOWLISTED_DOCKER_CONTAINERS),
        "demo_service_url": Config.DEMO_SERVICE_URL,
        "prometheus_url": Config.PROMETHEUS_URL,
        "slo_thresholds": {
            "max_latency_ms": Config.SLO_MAX_LATENCY_MS,
            "max_error_rate_pct": Config.SLO_MAX_ERROR_RATE,
            "max_db_pool_util": Config.SLO_MAX_DB_POOL_UTIL,
        },
    }


async def execute_allowlisted_action(
    action: Dict[str, Any],
    *,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Execute ONLY strictly allowlisted remediation actions — never arbitrary shell strings."""
    started = time.perf_counter()
    action_type = str(action.get("action_type", "manual_review"))
    target = str(action.get("target", "")).strip()
    now = datetime.now(timezone.utc).isoformat()

    if action_type not in ALLOWED_ACTIONS:
        return {
            "ok": False,
            "dry_run": dry_run,
            "action_type": action_type,
            "target": target,
            "executed_at": now,
            "latency_ms": 0.0,
            "detail": f"Action '{action_type}' rejected: not in ALLOWED_ACTIONS {ALLOWED_ACTIONS}.",
        }

    if action_type == "manual_review":
        return {
            "ok": True,
            "dry_run": dry_run,
            "action_type": action_type,
            "target": target,
            "executed_at": now,
            "latency_ms": 0.0,
            "detail": "Manual review required — no automated mutation executed.",
        }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action_type": action_type,
            "target": target,
            "executed_at": now,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "detail": f"[DRY RUN] Would execute allowlisted action '{action_type}' on target '{target}'.",
        }

    if action_type == "reset_demo_fault":
        url = f"{Config.DEMO_SERVICE_URL}/fault/reset"
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url)
            ok = 200 <= resp.status_code < 300
            return {
                "ok": ok,
                "dry_run": False,
                "action_type": action_type,
                "target": target or "demo-service",
                "executed_at": now,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "status_code": resp.status_code,
                "detail": resp.text[:400],
            }
        except Exception as exc:
            return {
                "ok": False,
                "dry_run": False,
                "action_type": action_type,
                "target": target or "demo-service",
                "executed_at": now,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "detail": f"Failed calling {url}: {exc}",
            }

    if action_type == "restart_container":
        if target not in Config.ALLOWLISTED_DOCKER_CONTAINERS:
            return {
                "ok": False,
                "dry_run": False,
                "action_type": action_type,
                "target": target,
                "executed_at": now,
                "latency_ms": 0.0,
                "detail": f"Target container '{target}' is NOT in ALLOWLISTED_DOCKER_CONTAINERS {Config.ALLOWLISTED_DOCKER_CONTAINERS}.",
            }
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "restart",
                target,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            ok = proc.returncode == 0
            return {
                "ok": ok,
                "dry_run": False,
                "action_type": action_type,
                "target": target,
                "executed_at": now,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "detail": (stdout if ok else stderr).decode("utf-8", errors="replace").strip()[:400],
            }
        except Exception as exc:
            return {
                "ok": False,
                "dry_run": False,
                "action_type": action_type,
                "target": target,
                "executed_at": now,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "detail": f"Docker restart failed: {exc}",
            }

    return {
        "ok": False,
        "dry_run": dry_run,
        "action_type": action_type,
        "target": target,
        "executed_at": now,
        "latency_ms": 0.0,
        "detail": "Unhandled action type.",
    }


async def verify_slo_recovery(
    *,
    source: str,
    retries: int | None = None,
    interval_seconds: float | None = None,
) -> Dict[str, Any]:
    """Verify post-remediation SLO health instead of blindly trusting exit code 0."""
    max_attempts = max(1, retries if retries is not None else Config.VERIFY_RETRIES)
    interval = interval_seconds if interval_seconds is not None else Config.VERIFY_INTERVAL_SECONDS
    checks: List[Dict[str, Any]] = []

    if source == "simulator":
        return {
            "recovered": True,
            "mode": "simulator",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "checks": [
                {
                    "check": "simulator_state_reset",
                    "ok": True,
                    "detail": "Simulator incident resolved; baseline metrics restored.",
                }
            ],
        }

    for attempt in range(1, max_attempts + 1):
        health = await exec_check_demo_health()
        prom_err = await exec_query_prometheus(
            '100 * (sum(rate(http_requests_total{status=~"5.."}[1m])) / clamp_min(sum(rate(http_requests_total[1m])), 0.001))'
        )
        health_data = health.get("data") if isinstance(health.get("data"), dict) else {}
        active_fault = health_data.get("active_fault") if health_data else None
        db_pool_util = float(health_data.get("db_pool_utilization", 0.0)) if health_data else 0.0
        latency_ok = float(health.get("latency_ms", 9999.0)) <= Config.SLO_MAX_LATENCY_MS

        error_rate_pct = None
        if prom_err.get("ok") and prom_err.get("data"):
            try:
                error_rate_pct = round(float(prom_err["data"][0]["value"][1]), 2)
            except (IndexError, KeyError, TypeError, ValueError):
                error_rate_pct = None

        err_ok = (error_rate_pct is None) or (error_rate_pct <= Config.SLO_MAX_ERROR_RATE)
        pool_ok = db_pool_util <= Config.SLO_MAX_DB_POOL_UTIL
        fault_cleared = active_fault in (None, "", "none")
        passed = bool(health.get("ok")) and latency_ok and pool_ok and fault_cleared and err_ok

        checks.append(
            {
                "attempt": attempt,
                "health_ok": bool(health.get("ok")),
                "health_latency_ms": health.get("latency_ms"),
                "active_fault": active_fault,
                "db_pool_utilization": db_pool_util,
                "prometheus_error_rate_pct": error_rate_pct,
                "passed": passed,
            }
        )
        if passed:
            return {
                "recovered": True,
                "mode": "live",
                "attempts": attempt,
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "checks": checks,
            }
        if attempt < max_attempts:
            await asyncio.sleep(interval)

    return {
        "recovered": False,
        "mode": "live",
        "attempts": max_attempts,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
    }
