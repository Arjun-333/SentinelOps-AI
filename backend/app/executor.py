import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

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


async def _prom_scalar(promql: str) -> Optional[float]:
    res = await exec_query_prometheus(promql)
    if not res.get("ok") or not res.get("data"):
        return None
    try:
        return float(res["data"][0]["value"][1])
    except (IndexError, KeyError, TypeError, ValueError):
        return None


async def _probe_pay_endpoint() -> Dict[str, Any]:
    """Live synthetic probe verifying the user-facing endpoint serves HTTP 200 within SLO."""
    started = time.perf_counter()
    url = f"{Config.DEMO_SERVICE_URL}/api/pay"
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "ok": resp.status_code == 200,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status_code": None,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "error": str(exc)[:200],
        }


async def verify_slo_recovery(
    *,
    source: str,
    retries: int | None = None,
    interval_seconds: float | None = None,
    required_consecutive_passes: int = 2,
) -> Dict[str, Any]:
    """Verify post-remediation SLO health without trailing-window false failures.

    Why not gate solely on Prometheus `rate(...[1m])`?
    Immediately after an instant fix, pre-fix 503s remain inside the trailing 60-second
    window and falsely fail recovery. Instead, we require `required_consecutive_passes`
    checks where:
      1. Live `/health` is HTTP 200, `active_fault == "none"`, pool util & latency in SLO.
      2. Live synthetic probe `GET /api/pay` returns HTTP 200 within SLO latency.
      3. Prometheus live gauges (if reachable): `up == 1` and `db_pool_in_use/max` in SLO.
      4. Prometheus monotonic 5xx counter delta shows ZERO new 5xx errors between checks.
    Trailing `1m` error rate is still recorded for operator observability.
    """
    max_attempts = max(required_consecutive_passes, retries if retries is not None else Config.VERIFY_RETRIES)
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

    prev_5xx: Optional[float] = None
    consecutive_passes = 0

    for attempt in range(1, max_attempts + 1):
        health, pay_probe, prom_up, prom_pool_util, current_5xx, trailing_1m_err = await asyncio.gather(
            exec_check_demo_health(),
            _probe_pay_endpoint(),
            _prom_scalar('up{job="sentinelops-demo-service"}'),
            _prom_scalar("db_pool_in_use / clamp_min(db_pool_max, 1)"),
            _prom_scalar('sum(http_requests_total{endpoint="/api/pay",status=~"5.."})'),
            _prom_scalar(
                '100 * (sum(rate(http_requests_total{endpoint="/api/pay",status=~"5.."}[1m])) '
                '/ clamp_min(sum(rate(http_requests_total{endpoint="/api/pay"}[1m])), 0.001))'
            ),
        )

        health_data = health.get("data") if isinstance(health.get("data"), dict) else {}
        active_fault = health_data.get("active_fault") if health_data else None
        db_pool_util = float(health_data.get("db_pool_utilization", 0.0)) if health_data else 0.0
        health_latency_ok = float(health.get("latency_ms", 9999.0)) <= Config.SLO_MAX_LATENCY_MS
        probe_latency_ok = float(pay_probe.get("latency_ms", 9999.0)) <= Config.SLO_MAX_LATENCY_MS

        # Counter delta ignores pre-fix 5xxs sitting inside Prometheus's trailing 1m window
        new_5xx_delta: Optional[float] = None
        if current_5xx is not None and prev_5xx is not None:
            new_5xx_delta = max(0.0, round(current_5xx - prev_5xx, 2))
        prev_5xx = current_5xx if current_5xx is not None else prev_5xx

        prom_up_ok = (prom_up is None) or (prom_up >= 1.0)
        prom_pool_ok = (prom_pool_util is None) or (prom_pool_util <= Config.SLO_MAX_DB_POOL_UTIL)
        no_new_5xx = (new_5xx_delta is None) or (new_5xx_delta == 0.0)
        pool_ok = db_pool_util <= Config.SLO_MAX_DB_POOL_UTIL
        fault_cleared = active_fault in (None, "", "none")

        passed = (
            bool(health.get("ok"))
            and health_latency_ok
            and pool_ok
            and fault_cleared
            and bool(pay_probe.get("ok"))
            and probe_latency_ok
            and prom_up_ok
            and prom_pool_ok
            and no_new_5xx
        )

        consecutive_passes = consecutive_passes + 1 if passed else 0

        checks.append(
            {
                "attempt": attempt,
                "health_ok": bool(health.get("ok")),
                "health_latency_ms": health.get("latency_ms"),
                "active_fault": active_fault,
                "db_pool_utilization": db_pool_util,
                "pay_probe_status": pay_probe.get("status_code"),
                "pay_probe_latency_ms": pay_probe.get("latency_ms"),
                "prom_up": prom_up,
                "prom_pool_utilization": round(prom_pool_util, 3) if prom_pool_util is not None else None,
                "new_5xx_delta": new_5xx_delta,
                "trailing_1m_error_rate_pct": round(trailing_1m_err, 2) if trailing_1m_err is not None else None,
                "consecutive_passes": consecutive_passes,
                "passed": passed,
            }
        )

        if consecutive_passes >= required_consecutive_passes:
            return {
                "recovered": True,
                "mode": "live",
                "attempts": attempt,
                "required_consecutive_passes": required_consecutive_passes,
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "checks": checks,
            }

        if attempt < max_attempts:
            await asyncio.sleep(interval)

    return {
        "recovered": False,
        "mode": "live",
        "attempts": max_attempts,
        "required_consecutive_passes": required_consecutive_passes,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
    }
