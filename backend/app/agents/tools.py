import asyncio
import re
import time
from typing import Any, Dict, List

import httpx
from langchain_core.tools import tool

from app.config import Config
from app.rag.hybrid import search_runbooks as hybrid_search_runbooks

_SHA_RE = re.compile(r"^[0-9a-fA-F]{4,40}$")


async def _run_cmd(args: List[str], timeout: float = 8.0) -> Dict[str, Any]:
    """Execute a safe fixed-argument subprocess (never shell=True)."""
    started = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": stdout.decode("utf-8", errors="replace").strip(),
            "stderr": stderr.decode("utf-8", errors="replace").strip(),
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    except asyncio.TimeoutError:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Command timed out after {timeout}s",
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    except FileNotFoundError:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Binary not found: {args[0]}",
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
    except Exception as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }


async def exec_query_prometheus(promql: str) -> Dict[str, Any]:
    started = time.perf_counter()
    url = f"{Config.PROMETHEUS_URL}/api/v1/query"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, params={"query": promql})
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if resp.status_code != 200:
            return {"ok": False, "tool": "query_prometheus", "args": {"promql": promql}, "latency_ms": latency_ms, "error": f"HTTP {resp.status_code}", "data": None}
        payload = resp.json()
        results = (payload.get("data") or {}).get("result") or []
        return {
            "ok": True,
            "tool": "query_prometheus",
            "args": {"promql": promql},
            "latency_ms": latency_ms,
            "data": results[:10],
            "summary": f"{len(results)} series returned from Prometheus",
        }
    except Exception as exc:
        return {
            "ok": False,
            "tool": "query_prometheus",
            "args": {"promql": promql},
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "error": str(exc)[:200],
            "data": None,
        }


async def exec_check_demo_health() -> Dict[str, Any]:
    started = time.perf_counter()
    url = f"{Config.DEMO_SERVICE_URL}/health"
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text[:300]}
        return {
            "ok": resp.status_code == 200,
            "tool": "check_demo_health",
            "args": {"url": url},
            "latency_ms": latency_ms,
            "status_code": resp.status_code,
            "data": body,
            "summary": f"HTTP {resp.status_code} ({latency_ms}ms)",
        }
    except Exception as exc:
        return {
            "ok": False,
            "tool": "check_demo_health",
            "args": {"url": url},
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            "error": str(exc)[:200],
            "data": None,
        }


async def exec_query_container_logs(container_name: str, tail: int = 30) -> Dict[str, Any]:
    tail_bounded = max(5, min(int(tail), 100))
    if container_name not in Config.ALLOWLISTED_DOCKER_CONTAINERS:
        return {
            "ok": False,
            "tool": "query_container_logs",
            "args": {"container_name": container_name, "tail": tail_bounded},
            "latency_ms": 0.0,
            "error": f"Container '{container_name}' is not in ALLOWLISTED_DOCKER_CONTAINERS.",
            "data": None,
        }
    res = await _run_cmd(["docker", "logs", "--tail", str(tail_bounded), container_name])
    combined = "\n".join(filter(None, [res["stdout"], res["stderr"]]))
    lines = combined.splitlines()[-tail_bounded:]
    return {
        "ok": res["ok"],
        "tool": "query_container_logs",
        "args": {"container_name": container_name, "tail": tail_bounded},
        "latency_ms": res["latency_ms"],
        "data": lines,
        "error": None if res["ok"] else res["stderr"][:200],
        "summary": f"{len(lines)} log line(s)" if res["ok"] else f"failed: {res['stderr'][:120]}",
    }


async def exec_inspect_container(container_name: str) -> Dict[str, Any]:
    if container_name not in Config.ALLOWLISTED_DOCKER_CONTAINERS:
        return {
            "ok": False,
            "tool": "inspect_container",
            "args": {"container_name": container_name},
            "latency_ms": 0.0,
            "error": f"Container '{container_name}' is not in ALLOWLISTED_DOCKER_CONTAINERS.",
            "data": None,
        }
    fmt = "{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}|{{.RestartCount}}|{{.State.StartedAt}}"
    res = await _run_cmd(["docker", "inspect", "--format", fmt, container_name])
    data = None
    if res["ok"] and "|" in res["stdout"]:
        parts = res["stdout"].split("|")
        data = {
            "status": parts[0],
            "exit_code": parts[1],
            "oom_killed": parts[2] == "true",
            "restart_count": int(parts[3]) if parts[3].isdigit() else 0,
            "started_at": parts[4],
        }
    return {
        "ok": res["ok"],
        "tool": "inspect_container",
        "args": {"container_name": container_name},
        "latency_ms": res["latency_ms"],
        "data": data,
        "error": None if res["ok"] else res["stderr"][:200],
        "summary": f"state={data['status']} restarts={data['restart_count']}" if data else f"failed: {res['stderr'][:120]}",
    }


async def exec_get_recent_git_commits(limit: int = 5) -> Dict[str, Any]:
    n = max(1, min(int(limit), 15))
    res = await _run_cmd(
        ["git", "-c", "safe.directory=*", "-C", str(Config.DEMO_REPO_PATH), "log", f"-n{n}", "--pretty=format:%h|%an|%ar|%s"]
    )
    commits = []
    if res["ok"] and res["stdout"]:
        for line in res["stdout"].splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append({"sha": parts[0], "author": parts[1], "when": parts[2], "message": parts[3]})
    return {
        "ok": res["ok"],
        "tool": "get_recent_git_commits",
        "args": {"limit": n},
        "latency_ms": res["latency_ms"],
        "data": commits,
        "error": None if res["ok"] else res["stderr"][:200],
        "summary": f"{len(commits)} recent commit(s)" if res["ok"] else f"failed: {res['stderr'][:120]}",
    }


async def exec_get_commit_diff(commit_sha: str) -> Dict[str, Any]:
    if not _SHA_RE.match(commit_sha.strip()):
        return {
            "ok": False,
            "tool": "get_commit_diff",
            "args": {"commit_sha": commit_sha},
            "latency_ms": 0.0,
            "error": "Invalid commit SHA format.",
            "data": None,
        }
    res = await _run_cmd(["git", "-c", "safe.directory=*", "-C", str(Config.DEMO_REPO_PATH), "show", "--stat", commit_sha.strip()])
    return {
        "ok": res["ok"],
        "tool": "get_commit_diff",
        "args": {"commit_sha": commit_sha},
        "latency_ms": res["latency_ms"],
        "data": res["stdout"][:2500] if res["ok"] else None,
        "error": None if res["ok"] else res["stderr"][:200],
        "summary": f"diff fetched for {commit_sha}" if res["ok"] else f"failed: {res['stderr'][:120]}",
    }


async def exec_search_runbooks(query: str, k: int = 3) -> Dict[str, Any]:
    started = time.perf_counter()
    hits, effective_mode = hybrid_search_runbooks(query, k=max(1, min(int(k), 5)), mode="hybrid")
    latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
    docs = [
        {"id": doc["id"], "title": doc["title"], "score": float(score), "content": doc["content"][:400]}
        for score, doc in hits
    ]
    return {
        "ok": True,
        "tool": "search_runbooks",
        "args": {"query": query, "k": k},
        "latency_ms": latency_ms,
        "mode": effective_mode,
        "data": docs,
        "summary": f"{len(docs)} runbook(s) via {effective_mode}",
    }


# ---------------------------------------------------------------------------
# LangChain Tool Wrappers for Real Tool-Calling Agents
# ---------------------------------------------------------------------------
@tool
async def query_prometheus(promql: str) -> Dict[str, Any]:
    """Query the live Prometheus HTTP API with a read-only PromQL expression."""
    return await exec_query_prometheus(promql)


@tool
async def check_demo_health() -> Dict[str, Any]:
    """Check the live health endpoint of the sandboxed demo-service."""
    return await exec_check_demo_health()


@tool
async def query_container_logs(container_name: str, tail: int = 30) -> Dict[str, Any]:
    """Fetch recent log lines from an allowlisted Docker container."""
    return await exec_query_container_logs(container_name, tail=tail)


@tool
async def inspect_container(container_name: str) -> Dict[str, Any]:
    """Inspect runtime state, exit code, OOMKilled flag, and restart count of an allowlisted container."""
    return await exec_inspect_container(container_name)


@tool
async def get_recent_git_commits(limit: int = 5) -> Dict[str, Any]:
    """Read the most recent git commits from the target repository."""
    return await exec_get_recent_git_commits(limit=limit)


@tool
async def get_commit_diff(commit_sha: str) -> Dict[str, Any]:
    """Inspect the summary diff stat for a specific git commit SHA."""
    return await exec_get_commit_diff(commit_sha)


@tool
async def search_runbooks(query: str, k: int = 3) -> Dict[str, Any]:
    """Search internal SRE runbooks and past postmortems using hybrid BM25 + dense RRF retrieval."""
    return await exec_search_runbooks(query, k=k)


READ_ONLY_TOOLS = [
    query_prometheus,
    check_demo_health,
    query_container_logs,
    inspect_container,
    get_recent_git_commits,
    get_commit_diff,
    search_runbooks,
]

TOOL_DISPATCH = {
    "query_prometheus": exec_query_prometheus,
    "check_demo_health": exec_check_demo_health,
    "query_container_logs": exec_query_container_logs,
    "inspect_container": exec_inspect_container,
    "get_recent_git_commits": exec_get_recent_git_commits,
    "get_commit_diff": exec_get_commit_diff,
    "search_runbooks": exec_search_runbooks,
}
