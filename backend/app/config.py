import os
from pathlib import Path
from typing import Dict, List, Tuple
from dotenv import load_dotenv

# Base directory of the backend package (independent of cwd or folder name)
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent

# Load environment variables from backend/.env if present
load_dotenv(BACKEND_DIR / ".env")

# Approximate USD per 1M tokens (input, output) for cost tracking.
# Keep explicit so interviewers can audit the exact assumptions.
MODEL_PRICING_PER_1M: Dict[str, Tuple[float, float]] = {
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.8-flash": (0.30, 2.50),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


class Config:
    BACKEND_DIR = BACKEND_DIR
    REPO_ROOT = REPO_ROOT
    DATA_DIR = BACKEND_DIR / "data"
    RUNBOOKS_PATH = BACKEND_DIR / "app" / "rag" / "runbooks.json"
    DB_PATH = Path(os.getenv("SENTINELOPS_DB_PATH", str(DATA_DIR / "sentinelops.db")))

    PORT = int(os.getenv("PORT", "8000"))
    HOST = os.getenv("HOST", "0.0.0.0")
    DEBUG = os.getenv("DEBUG", "false").lower() == "true"

    CORS_ORIGINS: List[str] = [
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,http://localhost:8080",
        ).split(",")
        if origin.strip()
    ]

    # LLM & Embedding configuration
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").lower()  # auto | gemini | openai | none
    EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "auto").lower()  # auto | gemini | openai | none
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip() or None
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip() or None
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    GEMINI_EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "models/gemini-embedding-001")
    OPENAI_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "25"))

    # Security / Auth (when API_KEY is set, operator mutations require X-API-Key)
    API_KEY = os.getenv("SENTINELOPS_API_KEY", "").strip() or None
    REQUIRE_AUTH = os.getenv("SENTINELOPS_REQUIRE_AUTH", "false").lower() == "true"
    ALERTMANAGER_WEBHOOK_SECRET = os.getenv("ALERTMANAGER_WEBHOOK_SECRET", "").strip() or None

    # Real observability & sandboxed remediation targets
    PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090").rstrip("/")
    DEMO_SERVICE_URL = os.getenv("DEMO_SERVICE_URL", "http://localhost:8090").rstrip("/")
    DEMO_REPO_PATH = Path(os.getenv("DEMO_REPO_PATH", str(REPO_ROOT)))
    ALLOWLISTED_DOCKER_CONTAINERS: List[str] = [
        c.strip()
        for c in os.getenv(
            "ALLOWLISTED_DOCKER_CONTAINERS",
            "sentinelops-demo-service",
        ).split(",")
        if c.strip()
    ]

    # SLO verification thresholds
    SLO_MAX_LATENCY_MS = float(os.getenv("SLO_MAX_LATENCY_MS", "500.0"))
    SLO_MAX_ERROR_RATE = float(os.getenv("SLO_MAX_ERROR_RATE", "5.0"))
    SLO_MAX_DB_POOL_UTIL = float(os.getenv("SLO_MAX_DB_POOL_UTIL", "0.85"))
    VERIFY_RETRIES = int(os.getenv("VERIFY_RETRIES", "5"))
    VERIFY_INTERVAL_SECONDS = float(os.getenv("VERIFY_INTERVAL_SECONDS", "2.0"))
