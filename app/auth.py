import base64
import hmac
import os
from typing import Optional

from fastapi import HTTPException, Request


def _presented_token(request: Request) -> Optional[str]:
    header = request.headers.get("Authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(value.strip()).decode("utf-8")
        except Exception:
            return None
        return decoded.partition(":")[2]  # any username; the password is the token
    return None


def require_dashboard_auth(request: Request) -> None:
    """Protects the dashboard and JSON API with DASHBOARD_TOKEN (Bearer or Basic password).

    Closed by default: if DASHBOARD_TOKEN is unset, every request is rejected.
    """
    expected = os.getenv("DASHBOARD_TOKEN")
    if not expected:
        raise HTTPException(status_code=503, detail="DASHBOARD_TOKEN not configured")
    token = _presented_token(request)
    if not token or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="PR Agent"'},
        )
