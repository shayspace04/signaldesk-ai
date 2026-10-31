#input_type_name: LinkIncidentInput
#output_type_name: LinkIncidentOutput
#function_name: link_incident
"""Create or update an incident linked to a signal. Idempotent: one active incident per signal. Sends Slack alert for high/critical and Gmail alert to manager with end-to-end notification tracking."""
import re
from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel
from lemma_sdk import FunctionContext, Pod

MANAGER_EMAIL = "shay24test@gmail.com"

SEVERITY_RANK = {"low": 0, "normal": 1, "high": 2, "urgent": 3}
SEVERITY_LABEL = {"low": "Low", "normal": "Medium", "high": "High", "urgent": "Critical"}
ACTIVE_STATUSES = ("open", "investigating")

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

def _get_existing_incident(pod, signal_id):
    """Return the first active incident matching signal_id, or None."""
    try:
        rows = _items(pod.records.list("incidents", filter=[
            {"field": "signal_id", "op": "eq", "value": signal_id},
        ], limit=20))
        for r in rows:
            if r.get("status") in ACTIVE_STATUSES:
                return r
    except Exception as e:
        raise RuntimeError(f"DEBUG: failed at _get_existing_incident: {e}")
    return None

class LinkIncidentInput(BaseModel):
    signal_id: str
    title: Optional[str] = None
    summary: Optional[str] = None
    blast_radius: Optional[str] = None
    severity: Optional[str] = "normal"
    status: Optional[str] = "open"
    description: Optional[str] = None
    workspace_id: Optional[str] = None
    workspace_name: Optional[str] = None
    recommended_action: Optional[str] = None
    dashboard_link: Optional[str] = None
    affected_customer_count: Optional[int] = None
    root_cause: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[list] = None
    recipient_email: Optional[str] = None

class LinkIncidentOutput(BaseModel):
    incident_id: str
    incident_updated: bool = False
    slack_alert_sent: bool = False
    email_sent: bool = False
    email_simulated: bool = False
    notification_created: bool = False
    gmail_message_id: Optional[str] = None
    email_delivery_status: Optional[str] = None
    failure_reason: Optional[str] = None

async def link_incident(ctx: FunctionContext, data: LinkIncidentInput) -> LinkIncidentOutput:
    pod = Pod.from_env()
    sig = pod.records.get("signals", data.signal_id)
    if not sig:
        raise RuntimeError(f"signal {data.signal_id} not found")

    # Count affected tickets
    try:
        ticket_rows = pod.records.list("tickets", filter=[{"field": "signal_id", "op": "eq", "value": data.signal_id}], limit=200)
        affected_count = len([item.to_dict() for item in ticket_rows.items]) if hasattr(ticket_rows, "items") else 0
    except Exception:
        affected_count = sig.get("evidence_count", 0)

    ws_id = data.workspace_id or sig.get("workspaceId") or ""
    ws_name = data.workspace_name or sig.get("workspaceName") or ""
    severity = (data.severity or "normal").lower()
    sev_label = SEVERITY_LABEL.get(severity, "Medium")
    title = data.title or f"[{sev_label.upper()}] {sig.get('name', 'Signal')}"

    # ── Dedup: reuse existing active incident ──────────────────────────────
    existing = _get_existing_incident(pod, data.signal_id)
    if existing:
        inc = existing
        inc_updated = True
        now = datetime.now(timezone.utc).isoformat()
        upd = {"last_detected_at": now}
        if data.title and data.title != inc.get("title"):
            upd["title"] = title
        new_sev_rank = SEVERITY_RANK.get(severity, -1)
        cur_sev_rank = SEVERITY_RANK.get(inc.get("severity"), -1)
        if new_sev_rank > cur_sev_rank:
            upd["severity"] = severity
        if data.summary:
            upd["summary"] = data.summary
        if data.description:
            upd["description"] = data.description
        old_count = inc.get("affected_ticket_count", 0) or 0
        if affected_count > old_count:
            upd["affected_ticket_count"] = affected_count
            upd["blast_radius"] = data.blast_radius or f"{affected_count} tickets, {sig.get('affected_customer_count', 0)} customers"
        if data.affected_customer_count is not None:
            upd["affected_customer_count"] = data.affected_customer_count
        if data.root_cause:
            upd["root_cause"] = data.root_cause
        if data.category:
            upd["category"] = data.category
        if data.tags is not None:
            upd["tags"] = data.tags
        pod.records.update("incidents", inc["id"], upd)
        _audit(pod, "incident.updated", actor_type="user",
               actor_user_id=str(ctx.user_id) if ctx.user_id else None,
               resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
               details={"title": title, "severity": severity,
                        "affected_tickets": affected_count,
                        "note": "Existing incident updated with new occurrences."},
               workspace_id=ws_id, workspace_name=ws_name)
    else:
        inc_record = {
            "title": title, "signal_id": data.signal_id, "status": data.status or "open",
            "severity": severity,
            "summary": data.summary or sig.get("summary"),
            "blast_radius": data.blast_radius or f"{affected_count} tickets, {sig.get('affected_customer_count', 0)} customers",
            "affected_ticket_count": affected_count,
            "description": data.description or f"Incident linked to signal: {sig.get('name')}",
            "workspaceId": ws_id,
            "workspaceName": ws_name,
        }
        if data.affected_customer_count is not None:
            inc_record["affected_customer_count"] = data.affected_customer_count
        elif sig.get("affected_customer_count"):
            inc_record["affected_customer_count"] = sig["affected_customer_count"]
        if data.root_cause:
            inc_record["root_cause"] = data.root_cause
        elif sig.get("root_cause"):
            inc_record["root_cause"] = sig["root_cause"]
        if data.category:
            inc_record["category"] = data.category
        elif sig.get("category"):
            inc_record["category"] = sig["category"]
        if data.tags is not None:
            inc_record["tags"] = data.tags
        elif sig.get("tags"):
            inc_record["tags"] = sig["tags"]
        try:
            inc = pod.records.create("incidents", inc_record)
        except Exception as e:
            raise RuntimeError(f"DEBUG: failed at pod.records.create('incidents'): {e}")
        # Resolve real server-assigned ID
        try:
            fresh = _items(pod.records.list("incidents", filter=[
                {"field": "signal_id", "op": "eq", "value": data.signal_id},
            ], sort=[{"field": "created_at", "direction": "desc"}], limit=1))
            if fresh:
                real = fresh[0]
                real_id = real.get("id") if isinstance(real, dict) else str(real)
                if real_id:
                    inc = real
        except Exception:
            pass
        inc_updated = False
        _audit(pod, "incident.created", actor_type="user",
               actor_user_id=str(ctx.user_id) if ctx.user_id else None,
               resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
               details={"severity": severity, "title": title, "affected_tickets": affected_count},
               workspace_id=ws_id, workspace_name=ws_name)

    # Slack alert for high/urgent (dedup: skip if already sent for this incident)
    slack_sent = False
    if severity in ("high", "urgent"):
        existing_slack = _items(pod.records.list("audit_logs", filter=[
            {"field": "action", "op": "eq", "value": "slack.alert_sent"},
            {"field": "resource_id", "op": "eq", "value": inc["id"]},
        ], limit=1))
        if not existing_slack:
            alert_msg = (f"🚨 SignalDesk Alert\n\nIncident:\n{title}\n\nSeverity:\n{sev_label}\n\n"
                         f"Linked Signal:\n{sig.get('name', 'Unknown')}\n\n"
                         f"Affected Customers:\n{sig.get('affected_customer_count', 0)}\n\n"
                         f"Priority Score:\n{sig.get('priority_score', 0)}\n\nManager Action Required")
            simulated = True
            try:
                pod.connectors.execute("slack", "send_message", {"channel": "#signaldesk-alerts", "text": alert_msg})
                simulated = False
            except Exception:
                pass
            _audit(pod, "slack.alert_sent", actor_type="system",
                   actor_user_id=str(ctx.user_id) if ctx.user_id else None,
                   resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
                   details={"severity": severity, "simulated": simulated, "message": alert_msg},
                   workspace_id=ws_id, workspace_name=ws_name)
            slack_sent = True

    # ── Gmail Alert Pipeline ──────────────────────────────────────────────
    email_sent = False
    gmail_message_id = None
    email_delivery_status = inc.get("email_delivery_status")
    failure_reason = None
    target_recipient = (data.recipient_email or inc.get("recipient") or MANAGER_EMAIL).strip()

    is_alert_severity = severity in ("high", "urgent")

    if not is_alert_severity:
        # Non-critical incidents do not trigger email alert
        email_delivery_status = "not_required"
        try:
            pod.records.update("incidents", inc["id"], {
                "email_sent": False,
                "email_delivery_status": "not_required",
            })
        except Exception:
            pass
    else:
        # Check deduplication: skip if already accepted by Gmail or delivered
        already_sent = (inc.get("email_sent") is True) or (inc.get("email_delivery_status") in ("accepted_by_gmail", "delivered"))
        if not already_sent:
            existing_audit = _items(pod.records.list("audit_logs", filter=[
                {"field": "action", "op": "in", "value": ["email.alert_accepted", "manager.email_sent"]},
                {"field": "resource_id", "op": "eq", "value": inc["id"]},
            ], limit=1))
            if existing_audit:
                already_sent = True

        if already_sent:
            email_sent = True
            gmail_message_id = inc.get("gmail_message_id")
            email_delivery_status = inc.get("email_delivery_status") or "accepted_by_gmail"
        else:
            # Validate recipient configuration
            if not target_recipient or not EMAIL_REGEX.match(target_recipient):
                failure_reason = f"Invalid recipient email address: '{target_recipient}'"
                email_delivery_status = "failed"
                try:
                    pod.records.update("incidents", inc["id"], {
                        "email_sent": False,
                        "email_delivery_status": "failed",
                        "email_failure_reason": failure_reason,
                        "recipient": target_recipient,
                    })
                except Exception:
                    pass
                _audit(pod, "email.alert_failed", actor_type="system",
                       resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
                       details={
                           "incident_id": inc["id"],
                           "recipient": target_recipient,
                           "notification_type": "incident_alert",
                           "failure_reason": failure_reason,
                           "delivery_status": "failed",
                           "retry_status": "none",
                       },
                       workspace_id=ws_id, workspace_name=ws_name)
            else:
                # Fetch linked ticket titles
                linked_ticket_titles = []
                try:
                    ticket_links = _items(pod.records.list("ticket_incidents", filter=[
                        {"field": "incident_id", "op": "eq", "value": inc["id"]},
                    ], limit=50))
                    for link in ticket_links:
                        t = pod.records.get("tickets", link.get("ticket_id"))
                        if t:
                            linked_ticket_titles.append(t.get("title") or t.get("customer_name") or t["id"])
                except Exception:
                    pass
                if not linked_ticket_titles:
                    linked_ticket_titles = [f"{affected_count} ticket(s) affected"]

                dash_link = data.dashboard_link or f"https://incident-desk.apps.lemma.work/incidents/{inc['id']}"
                root_cause = data.summary or sig.get("summary") or sig.get("root_cause") or "N/A"
                rec_action = data.recommended_action or "Investigate and resolve per incident response playbook"

                email_subject = f"[{sev_label.upper()}] Incident Alert – {title}"
                email_body = (
                    f"🚨 Incident Alert – SignalDesk\n\n"
                    f"Incident ID: {inc['id']}\n"
                    f"Incident Title: {title}\n"
                    f"Severity: {sev_label}\n"
                    f"Workspace: {ws_name or 'SignalDesk'}\n"
                    f"Linked Signal: {sig.get('name', 'Unknown')}\n"
                    f"Linked Tickets:\n"
                )
                for t in linked_ticket_titles:
                    email_body += f"  • {t}\n"
                email_body += (
                    f"\nNumber of Affected Customers: {sig.get('affected_customer_count', 0)}\n"
                    f"AI Root Cause: {root_cause}\n"
                    f"Recommended Action: {rec_action}\n"
                    f"Time Detected: {inc.get('created_at', datetime.now(timezone.utc).isoformat())}\n"
                    f"Dashboard Link: {dash_link}\n"
                )

                # Execute send with single retry for transient failures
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
                        pod.records.update("incidents", inc["id"], {
                            "email_sent": True,
                            "email_sent_at": now_iso,
                            "recipient": target_recipient,
                            "gmail_message_id": gmail_message_id,
                            "email_delivery_status": "accepted_by_gmail",
                            "email_subject": email_subject,
                            "email_failure_reason": None,
                            "email_retry_status": "none",
                            "email_retry_count": 0,
                        })
                    except Exception:
                        pass

                    _audit(pod, "email.alert_accepted", actor_type="system",
                           resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
                           details={
                               "incident_id": inc["id"],
                               "recipient": target_recipient,
                               "notification_type": "incident_alert",
                               "subject": email_subject,
                               "sending_timestamp": now_iso,
                               "provider_response": {"id": gmail_message_id} if gmail_message_id else {},
                               "delivery_status": "accepted_by_gmail",
                               "failure_reason": None,
                               "retry_status": "none",
                               "severity": severity,
                               "title": title,
                               "gmail_message_id": gmail_message_id,
                           },
                           workspace_id=ws_id, workspace_name=ws_name)
                    # Also log backwards-compatible manager.email_sent
                    _audit(pod, "manager.email_sent", actor_type="system",
                           resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
                           details={"to": target_recipient, "severity": severity, "title": title,
                                    "simulated": False, "incident_title": title,
                                    "gmail_message_id": gmail_message_id},
                           workspace_id=ws_id, workspace_name=ws_name)
                else:
                    email_sent = False
                    failure_reason = str(last_error or "Unknown Gmail sending error")
                    is_transient = "rate" in failure_reason.lower() or "50" in failure_reason or "timeout" in failure_reason.lower()
                    email_delivery_status = "retry_required" if is_transient else "failed"
                    retry_status = "retry_required" if is_transient else "exhausted"

                    try:
                        pod.records.update("incidents", inc["id"], {
                            "email_sent": False,
                            "email_delivery_status": email_delivery_status,
                            "email_failure_reason": failure_reason,
                            "email_retry_status": retry_status,
                            "recipient": target_recipient,
                            "email_subject": email_subject,
                        })
                    except Exception:
                        pass

                    _audit(pod, "email.alert_failed", actor_type="system",
                           resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
                           details={
                               "incident_id": inc["id"],
                               "recipient": target_recipient,
                               "notification_type": "incident_alert",
                               "subject": email_subject,
                               "sending_timestamp": now_iso,
                               "provider_response": {},
                               "delivery_status": email_delivery_status,
                               "failure_reason": failure_reason,
                               "retry_status": retry_status,
                           },
                           workspace_id=ws_id, workspace_name=ws_name)

    # In-app notification for managers
    notification_created = False
    try:
        _audit(pod, "manager.notification_created", actor_type="system",
               resource_type="incident", resource_id=inc["id"], signal_id=data.signal_id,
               details={"incident_title": title, "severity": severity,
                        "incident_id": inc["id"], "affected_tickets": affected_count,
                        "workspaceId": ws_id, "workspaceName": ws_name},
               workspace_id=ws_id, workspace_name=ws_name)
        notification_created = True
    except Exception:
        pass

    return LinkIncidentOutput(
        incident_id=inc["id"],
        incident_updated=inc_updated,
        slack_alert_sent=slack_sent,
        email_sent=email_sent,
        email_simulated=False,
        notification_created=notification_created,
        gmail_message_id=gmail_message_id,
        email_delivery_status=email_delivery_status,
        failure_reason=failure_reason,
    )
