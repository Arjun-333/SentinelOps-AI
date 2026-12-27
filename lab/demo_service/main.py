import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, List, Optional

import psycopg2
from psycopg2 import pool as pg_pool
from fastapi import FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("demo-service")

DATABASE_URL = os.getenv("DATABASE_URL", "")
POOL_MAX = int(os.getenv("DB_POOL_MAX", "8"))

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests handled by demo-service",
    ["method", "endpoint", "status"],
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["endpoint"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
DB_POOL_IN_USE = Gauge("db_pool_in_use", "Number of database connections currently checked out")
DB_POOL_MAX_GAUGE = Gauge("db_pool_max", "Maximum database pool size")
ACTIVE_FAULT = Gauge("active_fault_info", "Active injected fault indicator", ["fault"])

_lock = threading.Lock()
_connection_pool: Optional[pg_pool.ThreadedConnectionPool] = None
_leaked_conns: List[Any] = []
_leaked_memory: List[bytes] = []
_active_fault: str = "none"
_error_storm_enabled: bool = False
_latency_ms: int = 0


def _init_pool() -> None:
    global _connection_pool
    if not DATABASE_URL:
        logger.warning("DATABASE_URL not set; running with in-memory pool counter only.")
        return
    for attempt in range(1, 10):
        try:
            _connection_pool = pg_pool.ThreadedConnectionPool(minconn=1, maxconn=POOL_MAX, dsn=DATABASE_URL)
            logger.info("Connected to PostgreSQL pool (maxconn=%d).", POOL_MAX)
            return
        except Exception as exc:
            logger.warning("Waiting for PostgreSQL (%d/10): %s", attempt, exc)
            time.sleep(1.5)
    logger.error("Could not initialize PostgreSQL pool; continuing in degraded mode.")


def _update_fault_gauges() -> None:
    for f in ("none", "db_leak", "error_storm", "latency", "memory_leak"):
        ACTIVE_FAULT.labels(fault=f).set(1.0 if _active_fault == f else 0.0)
    DB_POOL_MAX_GAUGE.set(POOL_MAX)
    DB_POOL_IN_USE.set(len(_leaked_conns))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _init_pool()
    _update_fault_gauges()
    yield
    with _lock:
        for conn in _leaked_conns:
            try:
                if _connection_pool:
                    _connection_pool.putconn(conn)
                else:
                    conn.close()
            except Exception:
                pass
        _leaked_conns.clear()
        if _connection_pool:
            _connection_pool.closeall()


app = FastAPI(title="SentinelOps Lab Demo Service", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def instrument_http(request: Request, call_next):
    path = request.url.path
    if path == "/metrics":
        return await call_next(request)
    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        elapsed = time.perf_counter() - start
        REQUEST_COUNT.labels(method=request.method, endpoint=path, status=str(status_code)).inc()
        REQUEST_LATENCY.labels(endpoint=path).observe(elapsed)


@app.get("/metrics")
def metrics():
    _update_fault_gauges()
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    with _lock:
        in_use = len(_leaked_conns)
        util = round(in_use / max(POOL_MAX, 1), 3)
        fault = _active_fault
        mem_mb = round(sum(len(b) for b in _leaked_memory) / (1024 * 1024), 2)
    return {
        "status": "ok" if fault == "none" else "degraded",
        "service": "sentinelops-demo-service",
        "active_fault": fault,
        "db_pool_in_use": in_use,
        "db_pool_max": POOL_MAX,
        "db_pool_utilization": util,
        "latency_injection_ms": _latency_ms,
        "error_storm": _error_storm_enabled,
        "leaked_memory_mb": mem_mb,
        "postgres_connected": _connection_pool is not None,
    }


@app.get("/api/pay")
def process_payment():
    if _latency_ms > 0:
        time.sleep(_latency_ms / 1000.0)

    if _error_storm_enabled:
        logger.error("HTTP 500 simulated payment failure (error_storm fault active)")
        raise HTTPException(status_code=500, detail="Payment processor upstream failure (error_storm)")

    if _connection_pool is not None:
        conn = None
        try:
            conn = _connection_pool.getconn()
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        except psycopg2.pool.PoolError as exc:
            logger.error("psycopg2 PoolError: connection pool exhausted (%d/%d)", len(_leaked_conns), POOL_MAX)
            raise HTTPException(status_code=503, detail=f"DB connection pool exhausted: {exc}")
        finally:
            if conn is not None:
                _connection_pool.putconn(conn)
    elif len(_leaked_conns) >= POOL_MAX:
        logger.error("Simulated DB pool exhausted (%d/%d)", len(_leaked_conns), POOL_MAX)
        raise HTTPException(status_code=503, detail="DB connection pool exhausted")

    return {"status": "paid", "active_fault": _active_fault}


@app.post("/fault/db-leak")
def inject_db_leak():
    global _active_fault
    with _lock:
        _active_fault = "db_leak"
        leaked_now = 0
        while len(_leaked_conns) < POOL_MAX:
            if _connection_pool is not None:
                try:
                    conn = _connection_pool.getconn()
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_sleep(0.01)")
                    _leaked_conns.append(conn)
                except Exception:
                    break
            else:
                _leaked_conns.append(object())
            leaked_now += 1
        _update_fault_gauges()
    logger.warning("Injected REAL DB connection pool leak: leaked=%d total=%d/%d", leaked_now, len(_leaked_conns), POOL_MAX)
    return {"fault": "db_leak", "db_pool_in_use": len(_leaked_conns), "db_pool_max": POOL_MAX}


@app.post("/fault/error-storm")
def inject_error_storm():
    global _active_fault, _error_storm_enabled
    with _lock:
        _active_fault = "error_storm"
        _error_storm_enabled = True
        _update_fault_gauges()
    logger.warning("Injected HTTP 500 error storm on /api/pay")
    return {"fault": "error_storm", "enabled": True}


@app.post("/fault/latency")
def inject_latency(ms: int = 1500):
    global _active_fault, _latency_ms
    with _lock:
        _active_fault = "latency"
        _latency_ms = max(0, min(int(ms), 5000))
        _update_fault_gauges()
    logger.warning("Injected latency=%dms on /api/pay", _latency_ms)
    return {"fault": "latency", "latency_ms": _latency_ms}


@app.post("/fault/memory-leak")
def inject_memory_leak(mb: int = 64):
    global _active_fault
    size_mb = max(1, min(int(mb), 256))
    with _lock:
        _active_fault = "memory_leak"
        _leaked_memory.append(b"x" * (size_mb * 1024 * 1024))
        total_mb = round(sum(len(b) for b in _leaked_memory) / (1024 * 1024), 2)
        _update_fault_gauges()
    logger.warning("Injected memory allocation leak: total_mb=%.2f", total_mb)
    return {"fault": "memory_leak", "leaked_memory_mb": total_mb}


@app.post("/fault/reset")
def reset_faults():
    global _active_fault, _error_storm_enabled, _latency_ms
    with _lock:
        released = len(_leaked_conns)
        for conn in _leaked_conns:
            try:
                if _connection_pool is not None and hasattr(conn, "close"):
                    _connection_pool.putconn(conn)
            except Exception:
                pass
        _leaked_conns.clear()
        _leaked_memory.clear()
        _error_storm_enabled = False
        _latency_ms = 0
        _active_fault = "none"
        _update_fault_gauges()
    logger.info("Reset all faults; released=%d DB connection(s).", released)
    return {"status": "reset", "released_connections": released, "active_fault": "none"}
