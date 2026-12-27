import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ["LLM_PROVIDER"] = "none"
os.environ["EMBEDDING_PROVIDER"] = "none"

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.agents.graph import swarm_app  # noqa: E402
from app.agents.llm import ainvoke_structured, estimate_cost_usd  # noqa: E402
from app.agents.schemas import DetectionOutput  # noqa: E402
from app.agents.tools import exec_get_commit_diff, exec_query_container_logs  # noqa: E402
from app.config import Config  # noqa: E402
from app.executor import execute_allowlisted_action, verify_slo_recovery  # noqa: E402
from app.main import app, simulator  # noqa: E402
from app.rag.hybrid import search_runbooks  # noqa: E402
from app.rag.vector_store import LocalVectorStore  # noqa: E402


class SentinelOpsBackendTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_sentinelops.db"
        db.set_db_path(self.db_path)
        db.init_db(Config.RUNBOOKS_PATH)

        Config.API_KEY = None
        Config.REQUIRE_AUTH = False
        Config.ALERTMANAGER_WEBHOOK_SECRET = None
        Config.LLM_PROVIDER = "none"
        Config.EMBEDDING_PROVIDER = "none"

        simulator.scenarios = {k: dict(v) for k, v in simulator.scenarios.items() if k in simulator.builtin_ids}
        simulator.active_incident_id = None
        simulator.incident_start_time = None
        simulator.emitted_incident_log_indices = set()

        self.client = TestClient(app)

    def tearDown(self):
        Config.API_KEY = None
        Config.REQUIRE_AUTH = False
        Config.ALERTMANAGER_WEBHOOK_SECRET = None
        self._tmp.cleanup()

    def test_health_and_root(self):
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertEqual(root.json()["status"], "online")

        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertEqual(body["status"], "ok")
        self.assertGreaterEqual(body["runbooks_count"], 15)
        self.assertFalse(body["llm_configured"])

    def test_simulator_trigger_metrics_and_resolve(self):
        resp = self.client.post("/api/simulator/trigger", json={"incident_id": "DB_CONNECTION_EXHAUSTION"})
        self.assertEqual(resp.status_code, 200)
        simulator.incident_start_time -= 15.0
        state = self.client.get("/api/simulator/status").json()
        self.assertEqual(state["active_incident"]["id"], "DB_CONNECTION_EXHAUSTION")
        self.assertGreater(state["metrics"]["api-gateway"]["latency"], 100.0)
        self.assertGreater(state["metrics"]["payment-service"]["db_connections"], 50.0)

        resolved = self.client.post("/api/simulator/resolve")
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(resolved.json()["status"], "resolved")
        self.assertIsNone(resolved.json()["state"]["active_incident"])

    def test_custom_incident_crud_and_persistence(self):
        payload = {
            "id": "REDIS_OOM_TEST",
            "name": "Redis Cache Eviction Storm",
            "severity": "HIGH",
            "service": "redis-cache",
            "description": "Redis maxmemory limit reached causing evictions.",
            "logs": ["[ERROR] Redis OOM command not allowed"],
        }
        create = self.client.post("/api/incidents", json=payload)
        self.assertEqual(create.status_code, 201)
        self.assertIn("REDIS_OOM_TEST", db.list_custom_incidents())
        self.assertEqual(self.client.delete("/api/incidents/DB_CONNECTION_EXHAUSTION").status_code, 400)
        self.assertEqual(self.client.delete("/api/incidents/REDIS_OOM_TEST").status_code, 200)
        self.assertNotIn("REDIS_OOM_TEST", db.list_custom_incidents())

    def test_runbooks_crud_and_hybrid_rag_modes(self):
        add = self.client.post(
            "/api/runbooks",
            json={
                "id": "RUNBOOK_CUSTOM_MQ",
                "title": "RabbitMQ Dead Letter Queue Overflow",
                "category": "Runbook",
                "tags": "rabbitmq,dlq,queue",
                "content": "Inspect dead letter queue backlog and purge poison messages safely.",
            },
        )
        self.assertEqual(add.status_code, 200)

        for mode in ("tfidf", "bm25", "hybrid"):
            res = self.client.post("/api/rag/search", json={"query": "rabbitmq dead letter queue", "k": 2, "mode": mode})
            self.assertEqual(res.status_code, 200)
            results = res.json()
            self.assertGreaterEqual(len(results), 1)
            self.assertEqual(results[0]["doc"]["id"], "RUNBOOK_CUSTOM_MQ")

        hits, eff = search_runbooks("ExitCode 137 OOMKilled", k=2, mode="hybrid")
        self.assertTrue(eff.startswith("hybrid"))
        self.assertEqual(hits[0][1]["id"], "RUNBOOK_OOM_NODEJS")

        store = LocalVectorStore.from_db()
        self.assertGreaterEqual(len(store.similarity_search("hikari database pool", k=2)), 1)
        self.assertEqual(self.client.delete("/api/runbooks/RUNBOOK_CUSTOM_MQ").status_code, 200)

    def test_langgraph_routing_low_and_high_confidence(self):
        base_state = {
            "incident_id": "DB_CONNECTION_EXHAUSTION",
            "incident_name": "Database Connection Exhaustion",
            "source": "simulator",
            "severity": "CRITICAL",
            "service": "payment-service",
            "description": "Pool exhausted",
            "clues": {},
            "thread_id": "test-thread",
            "metrics": {},
            "logs": [],
            "alerts": [],
            "tool_calls": [],
            "detection_report": None,
            "rca_report": None,
            "retrieved_docs": None,
            "retrieval_mode": None,
            "search_query": None,
            "remediation_plan": None,
            "proposed_action": None,
            "postmortem_report": None,
            "ssh_commands": [],
            "approval_decision": None,
            "execution_result": None,
            "verification_result": None,
            "auto_execute": False,
            "mode": "fallback",
            "llm_model": None,
            "node_telemetry": [],
            "iteration_count": 0,
            "next_step": "",
            "agent_conversations": [],
            "rca_confidence": 0.0,
        }
        res_low = asyncio.run(swarm_app.ainvoke(base_state, config={"recursion_limit": 12}))
        self.assertIsNotNone(res_low["retrieved_docs"])
        self.assertGreater(len(res_low["retrieved_docs"]), 0)
        self.assertIn("payment-service", res_low["postmortem_report"])
        self.assertIsNotNone(res_low["proposed_action"])

        res_high = asyncio.run(
            swarm_app.ainvoke(
                {**base_state, "incident_id": "MISSING_ENV_CONFIG", "incident_name": "Missing Env Config", "service": "notification-service"},
                config={"recursion_limit": 12},
            )
        )
        self.assertIsNone(res_high["retrieved_docs"])
        self.assertGreaterEqual(res_high["rca_confidence"], 0.8)

    def test_alertmanager_webhook_deduplication_and_hitl_lifecycle(self):
        payload = {
            "alerts": [
                {
                    "status": "firing",
                    "labels": {"alertname": "DemoServiceDbPoolExhausted", "service": "sentinelops-demo-service", "severity": "critical"},
                    "annotations": {"description": "DB pool utilization > 85%"},
                    "fingerprint": "fp-db-leak-001",
                }
            ]
        }
        r1 = self.client.post("/api/webhooks/alertmanager", json=payload)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["results"][0]["action"], "created")
        inc_id = r1.json()["results"][0]["incident_id"]

        # Duplicate repeat alert must deduplicate instead of creating a second incident
        r2 = self.client.post("/api/webhooks/alertmanager", json=payload)
        self.assertEqual(r2.json()["results"][0]["action"], "deduplicated")
        self.assertEqual(r2.json()["results"][0]["incident_id"], inc_id)
        self.assertEqual(r2.json()["results"][0]["alert_count"], 2)

        # Investigate runs through durable SQLite checkpoint and pauses at HITL interrupt()
        inv = self.client.post(f"/api/incidents/active/{inc_id}/investigate")
        self.assertEqual(inv.status_code, 200)
        self.assertTrue(inv.json()["interrupted"])
        self.assertEqual(inv.json()["incident"]["status"], "awaiting_approval")
        self.assertIsNotNone(inv.json()["incident"]["proposed_action"])

        # Approve in dry_run mode resumes the checkpointed graph & auto-indexes postmortem
        appr = self.client.post(
            f"/api/incidents/active/{inc_id}/approve",
            json={"operator": "arjun", "comment": "Looks safe in dry-run", "dry_run": True},
        )
        self.assertEqual(appr.status_code, 200)
        self.assertEqual(appr.json()["incident"]["status"], "resolved")
        self.assertTrue(appr.json()["execution"]["dry_run"])

        detail = self.client.get(f"/api/incidents/active/{inc_id}").json()
        self.assertEqual(len(detail["approvals"]), 1)
        self.assertEqual(detail["approvals"][0]["operator"], "arjun")
        self.assertGreater(len(detail["node_telemetry"]), 0)

        # Verify auto-indexed postmortem exists in runbooks
        pm_id = detail["postmortem_id"]
        self.assertTrue(any(r["id"] == f"POSTMORTEM_{pm_id}" for r in db.list_runbooks()))

        # Metrics endpoint aggregates real recorded node telemetry
        metrics = self.client.get("/api/runs/metrics").json()
        self.assertGreater(metrics["total_node_runs"], 0)

    def test_hitl_reject_path(self):
        created = self.client.post(
            "/api/incidents/active",
            json={"title": "Suspicious spike", "service": "sentinelops-demo-service", "severity": "HIGH"},
        )
        self.assertEqual(created.status_code, 201)
        inc_id = created.json()["incident"]["id"]
        self.client.post(f"/api/incidents/active/{inc_id}/investigate")
        rej = self.client.post(
            f"/api/incidents/active/{inc_id}/reject",
            json={"operator": "oncall-lead", "comment": "Wait for traffic drain"},
        )
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.json()["incident"]["status"], "rejected")
        self.assertIsNone(rej.json()["execution"])

    def test_security_auth_and_allowlist_enforcement(self):
        # Enable API key auth
        Config.API_KEY = "super-secret-test-key"
        self.assertEqual(self.client.post("/api/runbooks", json={"id": "RB_X", "title": "Test", "content": "123456"}).status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/runbooks",
                json={"id": "RB_X", "title": "Test", "content": "123456"},
                headers={"X-API-Key": "wrong-key"},
            ).status_code,
            403,
        )
        ok = self.client.post(
            "/api/runbooks",
            json={"id": "RB_X", "title": "Test Runbook", "content": "Valid authenticated runbook content"},
            headers={"X-API-Key": "super-secret-test-key"},
        )
        self.assertEqual(ok.status_code, 200)

        # Executor strictly rejects non-allowlisted container & arbitrary action
        bad_action = asyncio.run(execute_allowlisted_action({"action_type": "rm_rf", "target": "/"}))
        self.assertFalse(bad_action["ok"])
        bad_container = asyncio.run(execute_allowlisted_action({"action_type": "restart_container", "target": "nova_db"}))
        self.assertFalse(bad_container["ok"])

        # Tools reject non-allowlisted container and invalid git SHA
        self.assertFalse(asyncio.run(exec_query_container_logs("nova_db"))["ok"])
        self.assertFalse(asyncio.run(exec_get_commit_diff("HEAD; rm -rf /"))["ok"])

    def test_verify_slo_recovery_handles_trailing_1m_window(self):
        # Trailing 1m error rate is still 85% from pre-fix 503s, but live /health, /api/pay,
        # Prometheus gauges, and monotonic 5xx delta are clean across 2 consecutive checks.
        healthy_resp = {
            "ok": True,
            "latency_ms": 20.0,
            "data": {"active_fault": "none", "db_pool_utilization": 0.0},
        }
        pay_ok = {"ok": True, "status_code": 200, "latency_ms": 25.0}

        async def fake_prom(query: str):
            if "up{" in query:
                return 1.0
            if "db_pool_in_use" in query:
                return 0.0
            if "rate(" in query:
                return 85.0  # stale trailing 1m errors from before fix
            return 42.0  # monotonic 5xx counter stays flat -> delta = 0

        with patch("app.executor.exec_check_demo_health", AsyncMock(return_value=healthy_resp)), \
             patch("app.executor._probe_pay_endpoint", AsyncMock(return_value=pay_ok)), \
             patch("app.executor._prom_scalar", side_effect=fake_prom):
            res = asyncio.run(verify_slo_recovery(source="alertmanager", retries=4, interval_seconds=0.0))

        self.assertTrue(res["recovered"])
        self.assertEqual(res["attempts"], 2)
        self.assertEqual(res["checks"][-1]["new_5xx_delta"], 0.0)
        self.assertEqual(res["checks"][-1]["trailing_1m_error_rate_pct"], 85.0)

        # If NEW 5xx errors keep incrementing, verifier MUST still report recovered=False
        counter_vals = iter([42.0, 45.0, 49.0])

        async def fake_prom_failing(query: str):
            if "up{" in query:
                return 1.0
            if "db_pool_in_use" in query:
                return 0.0
            if "rate(" in query:
                return 85.0
            return next(counter_vals)

        with patch("app.executor.exec_check_demo_health", AsyncMock(return_value=healthy_resp)), \
             patch("app.executor._probe_pay_endpoint", AsyncMock(return_value=pay_ok)), \
             patch("app.executor._prom_scalar", side_effect=fake_prom_failing):
            res_fail = asyncio.run(verify_slo_recovery(source="alertmanager", retries=3, interval_seconds=0.0))

        self.assertFalse(res_fail["recovered"])
        self.assertGreater(res_fail["checks"][-1]["new_5xx_delta"], 0.0)

    def test_structured_llm_telemetry_with_mock(self):
        parsed_obj = DetectionOutput(
            service="payment-service",
            severity="CRITICAL",
            trigger_reason="DB pool at 100%",
            classification="Pool Leak",
            thoughts="Mocked structured output verified.",
        )
        fake_raw = MagicMock()
        fake_raw.usage_metadata = {"input_tokens": 200, "output_tokens": 100}
        fake_structured = MagicMock()
        fake_structured.ainvoke = AsyncMock(return_value={"parsed": parsed_obj, "raw": fake_raw, "parsing_error": None})
        fake_llm = MagicMock()
        fake_llm.with_structured_output = MagicMock(return_value=fake_structured)

        with patch("app.agents.llm.get_llm_client", return_value=(fake_llm, "gemini-2.5-flash")):
            parsed, tel = asyncio.run(ainvoke_structured("detection", DetectionOutput, "test prompt"))

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.service, "payment-service")
        self.assertEqual(tel["mode"], "llm")
        self.assertEqual(tel["input_tokens"], 200)
        self.assertEqual(tel["output_tokens"], 100)
        self.assertAlmostEqual(tel["est_cost_usd"], estimate_cost_usd("gemini-2.5-flash", 200, 100), places=8)

    def test_swarm_sse_stream_persists_postmortem(self):
        self.assertEqual(self.client.get("/api/swarm/analyze").status_code, 400)
        self.client.post(
            "/api/incidents",
            json={
                "id": "CUSTOM_DNS_FAIL",
                "name": "Custom DNS Failure",
                "severity": "HIGH",
                "service": "edge-proxy",
                "description": "Upstream DNS lookup failed on edge-proxy.",
                "logs": ["[ERROR] NXDOMAIN internal.svc"],
            },
        )
        self.client.post("/api/simulator/trigger", json={"incident_id": "CUSTOM_DNS_FAIL"})
        events = []
        with self.client.stream("GET", "/api/swarm/analyze") as stream:
            self.assertEqual(stream.status_code, 200)
            for line in stream.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
        complete = [e for e in events if e.get("event") == "swarm_complete"][0]
        self.assertEqual(complete["status"], "awaiting_approval")
        self.assertIn("edge-proxy", complete["postmortem"])
        self.assertTrue(complete["postmortem_id"].startswith("PM-"))

    def test_assistant_interpret_and_query(self):
        interpret = self.client.post("/assistant/interpret", json={"transcript": "trigger auth memory leak"})
        self.assertEqual(interpret.status_code, 200)
        self.assertEqual(interpret.json()["params"]["incident_id"], "AUTH_SERVICE_MEMORY_LEAK")

        query = self.client.post(
            "/assistant/query",
            json={
                "question": "what is wrong?",
                "active_incident": {"id": "API_GATEWAY_TIMEOUT", "name": "API Gateway Route Timeout", "service": "api-gateway", "severity": "HIGH"},
            },
        )
        self.assertEqual(query.status_code, 200)
        self.assertIn("api-gateway", query.json()["answer"])


if __name__ == "__main__":
    unittest.main()
