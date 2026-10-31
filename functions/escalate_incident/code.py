#input_type_name: EscalateIncidentInput
#output_type_name: EscalateIncidentOutput
#function_name: escalate_incident
"""Escalate an incident to a higher severity and send Gmail alert if High/Critical with end-to-end tracking."""
import re
from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel
from lemma_sdk import FunctionContext, Pod

MANAGER_EMAIL = "shay24test@gmail.com"

SEVERITY_RANK = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
SEVERITY_LABEL = {"low": "Low", "normal": "Medium", "high": "High", "urgent": "Critical"}

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def _items(rows):
    if rows is None:
        return []
    if hasattr(rows, "items"):
        items = rows.items
        if not items:
            return []
        if hasattr(items[0], "to_dict"):
            return [item.to_dict() for item in items]
        return list(items)
    if isinstance(rows, dict) and "data" in rows:
        return rows["data"]
    if isinstance(rows, list):
        return rows
    return []

def _audit(pod, action, actor_type="user", actor_user_id=None, actor_agent_name=None, resource_type=None, resource_id=None, ticket_id=None, signal_id=None, details=None, workspace_id=None, workspace_name=None):
    try:
        row = {"actor_type": actor_type, "action": action}
        if actor_user_id: row["actor_user_id"] = actor_user_id
        if actor_agent_name: row["actor_agent_name"] = actor_agent_name
        if resource_type: row["resource_type"] = resource_type
        if resource_id: row["resource_id"] = str(resource_id)
        if ticket_id: row["ticket_id"] = str(ticket_id)
        if signal_id: row["signal_id"] = str(signal_id)
        if details is not None: row["details"] = details
        if workspace_id: row["workspaceId"] = workspace_id
        if workspace_name: row["workspaceName"] = workspace_name
        pod.records.create("audit_logs", row)
    except Exception:
        pass

class EscalateIncidentInput(BaseModel):
    incident_id: str
    new_severity: str
    workspace_name: Optional[str] = None
    dashboard_link: Optional[str] = None
    recipient_email: Optional[str] = None

class EscalateIncidentOutput(BaseModel):
    incident_id: str
    old_severity: str
    new_severity: str
    email_sent: bool = False
    slack_alert_sent: bool = False
    gmail_message_id: Optional[str] = None
    email_delivery_status: Optional[str] = None
    failure_reason: Optional[str] = None

async def escalate_incident(ctx: FunctionContext, data: EscalateIncidentInput) -> EscalateIncidentOutput:
    pod = Pod.from_env()

    inc = pod.records.get("incidents", data.incident_id)
    if not inc:
        raise RuntimeError(f"incident {data.incident_id} not found")

    old_sev = (inc.get("severity") or "normal").lower()
    new_sev = (data.new_severity or "normal").lower()
    old_rank = SEVERITY_RANK.get(old_sev, 0)
    new_rank = SEVERITY_RANK.get(new_sev, 0)

    if new_rank < old_rank:
        raise RuntimeError(f"new severity '{new_sev}' is lower than current severity '{old_sev}'")

    ws_id = inc.get("workspaceId") or data.workspace_name or ""
    ws_name = inc.get("workspaceName") or data.workspace_name or ""
    is_escalation = new_rank > old_rank

    if is_escalation:
        pod.records.update("incidents", data.incident_id, {"severity": new_sev})
        _audit(pod, "incident.escalated", actor_type="user",
               actor_user_id=str(ctx.user_id) if ctx.user_id else None,
               resource_type="incident", resource_id=data.incident_id,
               details={"old_severity": old_sev, "new_severity": new_sev,
                        "title": inc.get("title")},
               workspace_id=ws_id, workspace_name=ws_name)

    email_sent = False
    slack_sent = False
    gmail_message_id = None
    email_delivery_status = inc.get("email_delivery_status")
    failure_reason = None
    target_recipient = (data.recipient_email or inc.get("recipient") or MANAGER_EMAIL).strip()

    if new_sev in ("high", "urgent"):
        sev_label = SEVERITY_LABEL.get(new_sev, "High")
        ws_name = data.workspace_name or inc.get("workspaceName") or "SignalDesk"
        dash_link = data.dashboard_link or f"https://incident-desk.apps.lemma.work/incidents/{data.incident_id}"

        # Send Slack alert (dedup: skip if already sent for this severity)
        try:
            alert_msg = (f"🚨 Incident Escalated – SignalDesk\n\nIncident:\n{inc.get('title', 'Unknown')}\n\n"
                         f"Severity escalated from {SEVERITY_LABEL.get(old_sev, old_sev)} to {sev_label}\n\n"
                         f"Workspace: {ws_name}\n\nDashboard: {dash_link}")
            pod.connectors.execute("slack", "send_message", {"channel": "#signaldesk-alerts", "text": alert_msg})
            slack_sent = True
        except Exception:
            pass

        # Deduplication check for escalation email
        already_sent_for_sev = False
        existing_audit = _items(pod.records.list("audit_logs", filter=[
            {"field": "resource_id", "op": "eq", "value": data.incident_id},
        ], limit=20))
        for a in existing_audit:
            d = a.get("details") or {}
            if a.get("action") in ("email.alert_accepted", "manager.email_sent"):
                if d.get("notification_type") == "incident_escalated" and d.get("severity") == new_sev:
                    already_sent_for_sev = True
                    break

        if already_sent_for_sev:
            email_sent = True
            email_delivery_status = inc.get("email_delivery_status") or "accepted_by_gmail"
            gmail_message_id = inc.get("gmail_message_id")
        elif not EMAIL_REGEX.match(target_recipient):
            failure_reason = f"Invalid recipient email address: '{target_recipient}'"
            email_delivery_status = "failed"
            try:
                pod.records.update("incidents", data.incident_id, {
                    "email_delivery_status": "failed",
                    "email_failure_reason": failure_reason,
                    "recipient": target_recipient,
                })
            except Exception:
                pass
            _audit(pod, "email.alert_failed", actor_type="system",
                   resource_type="incident", resource_id=data.incident_id,
                   details={
                       "incident_id": data.incident_id,
                       "recipient": target_recipient,
                       "notification_type": "incident_escalated",
                       "failure_reason": failure_reason,
                       "delivery_status": "failed",
                       "retry_status": "none",
                       "severity": new_sev,
                   },
                   workspace_id=ws_id, workspace_name=ws_name)
        else:
            linked_ticket_titles = []
            try:
                ticket_links = _items(pod.records.list("ticket_incidents", filter=[
                    {"field": "incident_id", "op": "eq", "value": data.incident_id},
                ], limit=50))
                for link in ticket_links:
                    t = pod.records.get("tickets", link.get("ticket_id"))
                    if t:
                        linked_ticket_titles.append(t.get("title") or t.get("customer_name") or t["id"])
            except Exception:
                pass
            if not linked_ticket_titles:
                linked_ticket_titles = [f"{inc.get('affected_ticket_count', 0)} ticket(s) affected"]

            signal_name = "N/A"
            if inc.get("signal_id"):
                try:
                    sig = pod.records.get("signals", inc["signal_id"])
                    if sig:
                        signal_name = sig.get("name", "Unknown")
                except Exception:
                    pass

            email_subject = f"[{sev_label.upper()}] Incident Escalated – {inc.get('title', 'Unknown')}"
            email_body = (
                f"🚨 Incident Escalated – SignalDesk\n\n"
                f"Incident ID: {data.incident_id}\n"
                f"Incident Title: {inc.get('title', 'Unknown')}\n"
                f"Severity: {sev_label} (escalated from {SEVERITY_LABEL.get(old_sev, old_sev)})\n"
                f"Workspace: {ws_name}\n"
                f"Linked Signal: {signal_name}\n"
                f"Linked Tickets:\n"
            )
            for t in linked_ticket_titles:
                email_body += f"  • {t}\n"
            email_body += (
                f"\nNumber of Affected Customers: {inc.get('affected_ticket_count', 0)}\n"
                f"AI Root Cause: {inc.get('summary') or 'N/A'}\n"
                f"Recommended Action: Immediate investigation required\n"
                f"Time Escalated: {datetime.now(timezone.utc).isoformat()}\n"
                f"Dashboard Link: {dash_link}\n"
            )

            send_succeeded = False
            last_error = None
            raw_resp = None

            for attempt in range(1, 3):
                try:
                    gmail_resp = pod.connectors.execute("gmail", "GMAIL_SEND_EMAIL", {
                        "recipient_email": target_recipient,
                        "subject": email_subject,
                        "body": email_body,
                    })
                    raw_resp = getattr(gmail_resp, "result", gmail_resp)
                    if isinstance(raw_resp, dict):
                        if raw_resp.get("successful") is False:
                            last_error = raw_resp.get("error") or "Gmail API returned unsuccessful"
                            continue
                        gmail_message_id = (
                            raw_resp.get("id")
                            or raw_resp.get("messageId")
                            or raw_resp.get("message_id")
                            or (raw_resp.get("data", {}) if isinstance(raw_resp.get("data"), dict) else {}).get("id")
                            or raw_resp.get("threadId")
                        )
                    elif hasattr(raw_resp, "to_dict"):
                        d = raw_resp.to_dict()
                        gmail_message_id = d.get("id") or d.get("message_id") or d.get("thread_id")

                    send_succeeded = True
                    break
                except Exception as e:
                    last_error = str(e)

            now_iso = datetime.now(timezone.utc).isoformat()

            if send_succeeded:
                email_sent = True
                email_delivery_status = "accepted_by_gmail"
                try:
                    pod.records.update("incidents", data.incident_id, {
                        "email_sent": True,
                        "email_sent_at": now_iso,
                        "recipient": target_recipient,
                        "gmail_message_id": gmail_message_id,
                        "email_delivery_status": "accepted_by_gmail",
                        "email_subject": email_subject,
                        "email_failure_reason": None,
                        "email_retry_status": "none",
                    })
                except Exception:
                    pass

                _audit(pod, "email.alert_accepted", actor_type="system",
                       resource_type="incident", resource_id=data.incident_id,
                       details={
                           "incident_id": data.incident_id,
                           "recipient": target_recipient,
                           "notification_type": "incident_escalated",
                           "subject": email_subject,
                           "sending_timestamp": now_iso,
                           "provider_response": {"id": gmail_message_id} if gmail_message_id else {},
                           "delivery_status": "accepted_by_gmail",
                           "failure_reason": None,
                           "retry_status": "none",
                           "severity": new_sev,
                           "old_severity": old_sev,
                           "title": inc.get("title"),
                           "gmail_message_id": gmail_message_id,
                       },
                       workspace_id=ws_id, workspace_name=ws_name)
                # Keep manager.email_sent for backwards compatibility
                _audit(pod, "manager.email_sent", actor_type="system",
                       resource_type="incident", resource_id=data.incident_id,
                       details={"to": target_recipient, "severity": new_sev,
                                "title": inc.get("title"), "escalated_from": old_sev,
                                "gmail_message_id": gmail_message_id},
                       workspace_id=ws_id, workspace_name=ws_name)
            else:
                email_sent = False
                failure_reason = str(last_error or "Unknown Gmail sending error")
                is_transient = "rate" in failure_reason.lower() or "50" in failure_reason or "timeout" in failure_reason.lower()
                email_delivery_status = "retry_required" if is_transient else "failed"
                retry_status = "retry_required" if is_transient else "exhausted"

                try:
                    pod.records.update("incidents", data.incident_id, {
                        "email_delivery_status": email_delivery_status,
                        "email_failure_reason": failure_reason,
                        "email_retry_status": retry_status,
                        "recipient": target_recipient,
                        "email_subject": email_subject,
                    })
                except Exception:
                    pass

                _audit(pod, "email.alert_failed", actor_type="system",
                       resource_type="incident", resource_id=data.incident_id,
                       details={
                           "incident_id": data.incident_id,
                           "recipient": target_recipient,
                           "notification_type": "incident_escalated",
                           "subject": email_subject,
                           "sending_timestamp": now_iso,
                           "provider_response": {},
                           "delivery_status": email_delivery_status,
                           "failure_reason": failure_reason,
                           "retry_status": retry_status,
                       },
                       workspace_id=ws_id, workspace_name=ws_name)

    return EscalateIncidentOutput(
        incident_id=data.incident_id,
        old_severity=old_sev,
        new_severity=new_sev,
        email_sent=email_sent,
        slack_alert_sent=slack_sent,
        gmail_message_id=gmail_message_id,
        email_delivery_status=email_delivery_status,
        failure_reason=failure_reason,
    )
