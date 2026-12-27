import secrets
from typing import Optional

from fastapi import Header, HTTPException, status

from app.config import Config


def _is_auth_enforced() -> bool:
    return bool(Config.API_KEY) or Config.REQUIRE_AUTH


def require_operator(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> str:
    """Enforce operator API key auth when SENTINELOPS_API_KEY or REQUIRE_AUTH is enabled.

    Returns the caller identity string for audit trails.
    """
    if not _is_auth_enforced():
        return "local-dev"

    if not Config.API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is enforced (SENTINELOPS_REQUIRE_AUTH=true) but SENTINELOPS_API_KEY is not configured.",
        )

    if not x_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header for operator action.",
        )

    if not secrets.compare_digest(x_api_key, Config.API_KEY):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-API-Key for operator action.",
        )

    return "operator-api-key"


def verify_webhook_secret(
    x_webhook_secret: Optional[str] = Header(default=None, alias="X-Webhook-Secret"),
) -> None:
    """Verify Alertmanager webhook shared secret when configured."""
    if not Config.ALERTMANAGER_WEBHOOK_SECRET:
        return

    if not x_webhook_secret or not secrets.compare_digest(
        x_webhook_secret, Config.ALERTMANAGER_WEBHOOK_SECRET
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Webhook-Secret header.",
        )
