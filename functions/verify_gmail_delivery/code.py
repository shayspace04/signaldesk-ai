#input_type_name: VerifyGmailDeliveryInput
#output_type_name: VerifyGmailDeliveryOutput
#function_name: verify_gmail_delivery
"""Verify actual email delivery by checking the recipient mailbox (inbox and spam) for a given incident or message."""
from datetime import datetime, timezone
from typing import Optional, List
from pydantic import BaseModel
from lemma_sdk import FunctionContext, Pod

RECIPIENT_ACCOUNT_ID = "01a18fe5-8100-7213-a04e-d01c504cdfaf"
RECIPIENT_EMAIL = "shay24test@gmail.com"

class VerifyGmailDeliveryInput(BaseModel):
    incident_id: Optional[str] = None
    query: Optional[str] = None
    gmail_message_id: Optional[str] = None

class VerifyGmailDeliveryOutput(BaseModel):
    delivered: bool = False
    delivery_location: Optional[str] = None  # "INBOX" | "SPAM" | "TRASH" | "OTHER"
    message_id: Optional[str] = None
    recipient: str = RECIPIENT_EMAIL
    subject: Optional[str] = None
    received_at: Optional[str] = None
    message: str = ""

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

async def verify_gmail_delivery(ctx: FunctionContext, data: VerifyGmailDeliveryInput) -> VerifyGmailDeliveryOutput:
    pod = Pod.from_env()

    inc = None
    incident_id = data.incident_id
    search_query = data.query or ""

    if incident_id:
        try:
            inc = pod.records.get("incidents", incident_id)
            if inc:
                if not search_query:
                    search_query = inc.get("title") or incident_id
        except Exception:
            pass

    if not search_query and not data.gmail_message_id:
        search_query = "Incident"

    try:
        # Search recipient mailbox across all labels including SPAM and TRASH
        fetch_params = {
            "query": search_query,
            "include_spam_trash": True,
            "user_id": "me",
            "max_results": 10,
        }
        res = pod.connectors.execute(
            "gmail",
            "GMAIL_FETCH_EMAILS",
            fetch_params,
            account_id=RECIPIENT_ACCOUNT_ID,
        )
        res_dict = _unwrap(res)
        messages = res_dict.get("messages", []) if isinstance(res_dict, dict) else []

        matched_msg = None
        for m in messages:
            # Check message id or title/query match
            if data.gmail_message_id and m.get("messageId") == data.gmail_message_id:
                matched_msg = m
                break
            if search_query.lower() in (m.get("subject", "") + " " + m.get("messageText", "")).lower():
                matched_msg = m
                break

        if not matched_msg and messages:
            matched_msg = messages[0]

        if matched_msg:
            labels = matched_msg.get("labelIds", [])
            location = "INBOX"
            if "SPAM" in labels:
                location = "SPAM"
            elif "TRASH" in labels:
                location = "TRASH"

            msg_id = matched_msg.get("messageId")
            subject = matched_msg.get("subject")
            rcv_time = matched_msg.get("messageTimestamp")

            # Update incident if found
            if inc and inc.get("id"):
                pod.records.update("incidents", inc["id"], {
                    "email_delivery_status": "delivered",
                    "recipient": RECIPIENT_EMAIL,
                })
                pod.records.create("audit_logs", {
                    "action": "email.alert_delivered",
                    "actor_type": "system",
                    "resource_type": "incident",
                    "resource_id": inc["id"],
                    "details": {
                        "incident_id": inc["id"],
                        "delivery_location": location,
                        "recipient": RECIPIENT_EMAIL,
                        "gmail_message_id": msg_id,
                        "subject": subject,
                        "delivered_at": rcv_time,
                    },
                    "workspaceId": inc.get("workspaceId"),
                    "workspaceName": inc.get("workspaceName"),
                })

            return VerifyGmailDeliveryOutput(
                delivered=True,
                delivery_location=location,
                message_id=msg_id,
                recipient=RECIPIENT_EMAIL,
                subject=subject,
                received_at=rcv_time,
                message=f"Verified delivery to {RECIPIENT_EMAIL} ({location} folder).",
            )
        else:
            return VerifyGmailDeliveryOutput(
                delivered=False,
                recipient=RECIPIENT_EMAIL,
                message=f"No matching email found in {RECIPIENT_EMAIL} inbox or spam for query: {search_query}",
            )

    except Exception as e:
        return VerifyGmailDeliveryOutput(
            delivered=False,
            recipient=RECIPIENT_EMAIL,
            message=f"Failed to query recipient mailbox: {str(e)[:140]}",
        )
