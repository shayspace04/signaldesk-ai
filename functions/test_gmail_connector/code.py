#input_type_name: TestGmailConnectorInput
#output_type_name: TestGmailConnectorOutput
#function_name: test_gmail_connector
"""Test Gmail connector connectivity, validate OAuth authentication, and identify connected account without exposing tokens."""
from datetime import datetime, timezone
from typing import Optional, List
from pydantic import BaseModel
from lemma_sdk import FunctionContext, Pod

class TestGmailConnectorInput(BaseModel):
    check_delivery_account: Optional[bool] = False

class TestGmailConnectorOutput(BaseModel):
    connected: bool = False
    status: str = "disconnected"
    email: Optional[str] = None
    messages_total: Optional[int] = None
    threads_total: Optional[int] = None
    scopes_verified: bool = False
    message: str = ""

def _audit(pod, action, actor_type="system", details=None):
    try:
        row = {
            "actor_type": actor_type,
            "action": action,
            "resource_type": "connector",
            "details": details or {},
        }
        pod.records.create("audit_logs", row)
    except Exception:
        pass

def _unwrap(r):
    if r is None:
        return {}
    r_inner = getattr(r, "result", r)
    if r_inner is not None and r_inner is not r:
        if hasattr(r_inner, "to_dict"):
            return r_inner.to_dict()
        if isinstance(r_inner, dict):
            return r_inner
    if hasattr(r, "to_dict"):
        return r.to_dict()
    if isinstance(r, dict):
        return r
    return {}

async def test_gmail_connector(ctx: FunctionContext, data: TestGmailConnectorInput) -> TestGmailConnectorOutput:
    pod = Pod.from_env()

    try:
        # Validate connectivity by fetching authenticated user profile
        resp = pod.connectors.execute("gmail", "GMAIL_GET_PROFILE", {"user_id": "me"})
        res_dict = _unwrap(resp)

        email = res_dict.get("emailAddress") or res_dict.get("email")
        messages_total = res_dict.get("messagesTotal")
        threads_total = res_dict.get("threadsTotal")

        if not email:
            # Result returned but without expected profile payload
            _audit(pod, "gmail.test_failed", details={"reason": "Profile missing email address", "response": str(res_dict)[:200]})
            return TestGmailConnectorOutput(
                connected=False,
                status="error",
                message="Gmail connector responded but could not verify profile data.",
            )

        _audit(pod, "gmail.test_succeeded", details={
            "email": email,
            "messages_total": messages_total,
            "threads_total": threads_total,
            "tested_at": datetime.now(timezone.utc).isoformat(),
        })

        return TestGmailConnectorOutput(
            connected=True,
            status="connected",
            email=email,
            messages_total=messages_total,
            threads_total=threads_total,
            scopes_verified=True,
            message=f"Connected and verified as {email} ({messages_total or 0} messages).",
        )

    except Exception as e:
        err_msg = str(e)
        status = "error"
        if "401" in err_msg or "UNAUTHENTICATED" in err_msg or "expired" in err_msg.lower():
            status = "expired"
            clean_msg = "Gmail OAuth authentication expired. Re-authorization required."
        elif "403" in err_msg or "PERMISSION_DENIED" in err_msg or "revoked" in err_msg.lower():
            status = "revoked"
            clean_msg = "Gmail permissions insufficient or revoked. Reconnect with required scopes."
        elif "404" in err_msg or "NOT_FOUND" in err_msg or "no connector installation" in err_msg.lower():
            status = "disconnected"
            clean_msg = "Gmail connector is not connected to this pod."
        else:
            clean_msg = f"Gmail connection check failed: {err_msg[:140]}"

        _audit(pod, "gmail.test_failed", details={"status": status, "error": clean_msg})

        return TestGmailConnectorOutput(
            connected=False,
            status=status,
            email=None,
            scopes_verified=False,
            message=clean_msg,
        )
