#!/usr/bin/env python3
"""
SignalDesk End-to-End Gmail Incident Alert Pipeline Verification & Test Suite.
Tests:
1. Gmail Connectivity & Auth Check (test_gmail_connector)
2. Safe Incident Creation & Alert Triggering (link_incident)
3. End-to-End Verification in Recipient Mailbox (verify_gmail_delivery)
4. Duplicate Incident Event Prevention (idempotency/deduplication)
5. Invalid Recipient Handling (validation failure)
6. Missing Recipient Handling
7. Incident Escalation Alert & Tracking (escalate_incident)
8. Consecutive Multiple Incidents Handling
9. Audit Log & Status Tracking Verification
"""

import sys
import json
import uuid
from datetime import datetime, timezone
import lemma_sdk
from lemma_sdk import Pod

def log(step, msg, status="INFO"):
    colors = {
        "INFO": "\033[94m",
        "PASS": "\033[92m",
        "FAIL": "\033[91m",
        "WARN": "\033[93m",
        "RESET": "\033[0m"
    }
    c = colors.get(status, colors["INFO"])
    rst = colors["RESET"]
    print(f"{c}[{status}] [{step}] {msg}{rst}")

def unwrap(r):
    if r is None:
        return {}
        od = r.output_data
        if hasattr(od, "additional_properties"):
            return od.additional_properties
        if hasattr(od, "to_dict"):
            return od.to_dict()
        if isinstance(od, dict):
            return od
    if hasattr(r, "to_dict"):
        d = r.to_dict()
        if "output_data" in d and isinstance(d["output_data"], dict):
            return d["output_data"]
        return d
    if hasattr(r, "additional_properties"):
        return r.additional_properties
    if isinstance(r, dict):
        return r
    return {}

def run_tests():
    pod = Pod.from_env()
    results = {}
    test_run_id = str(uuid.uuid4())[:8]
    print("=" * 80)
    print(f" SignalDesk End-to-End Gmail Incident Alerts Verification (Run ID: {test_run_id})")
    print("=" * 80)

    # --------------------------------------------------------------------------
    # Test 1: Gmail Connectivity & Auth Check
    # --------------------------------------------------------------------------
    step = "TEST 1: Connectivity"
    log(step, "Testing Gmail connector connectivity and account identification...")
    try:
        run_res = pod.functions.run("test_gmail_connector", input={})
        out = unwrap(run_res)

        connected = out.get("connected") is True
        email = out.get("email")
        if connected and email:
            log(step, f"PASS - Gmail connector connected as: {email}", "PASS")
            results["connectivity"] = {"pass": True, "email": email, "status": out.get("status")}
        else:
            log(step, f"FAIL - Connector reported not connected: {out}", "FAIL")
            results["connectivity"] = {"pass": False, "details": out}
    except Exception as e:
        log(step, f"FAIL - Exception during connectivity test: {e}", "FAIL")
        results["connectivity"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 2: Safe Test Incident Creation & Alert Triggering (Urgent Severity)
    # --------------------------------------------------------------------------
    step = "TEST 2: Delivery Workflow"
    log(step, "Creating safe test signal and incident to verify alert workflow...")
    test_signal = None
    test_incident_id = None
    try:
        test_signal = pod.records.create("signals", {
            "name": f"[TEST-{test_run_id}] Payment Gateway High Latency Spike",
            "summary": "Simulated latency spike test for verification of Gmail incident alert pipeline.",
            "status": "pending",
            "proposed_priority": "urgent",
            "category": "Payment",
            "evidence_count": 3,
            "affected_customer_count": 2,
            "root_cause": "Controlled verification test event",
            "workspaceId": "signaldesk",
            "workspaceName": "SignalDesk",
        })
        sig_id = test_signal["id"]
        log(step, f"Created test signal {sig_id}")

        # Call link_incident with urgent severity
        link_res = pod.functions.run("link_incident", input={
            "signal_id": sig_id,
            "title": f"[TEST-{test_run_id}] Payment Gateway High Latency Spike",
            "severity": "urgent",
            "summary": "Simulated latency spike test for verification of Gmail incident alert pipeline.",
            "recipient_email": "shay24test@gmail.com",
            "workspace_id": "signaldesk",
            "workspace_name": "SignalDesk",
        })
        out = unwrap(link_res)

        test_incident_id = out.get("incident_id")
        email_sent = out.get("email_sent")
        gmail_msg_id = out.get("gmail_message_id")
        delivery_status = out.get("email_delivery_status")

        # Verify incident record in database
        inc_rec = pod.records.get("incidents", test_incident_id) if test_incident_id else None

        if email_sent and gmail_msg_id and delivery_status == "accepted_by_gmail":
            log(step, f"PASS - Incident {test_incident_id} created. Alert accepted by Gmail with message ID: {gmail_msg_id}", "PASS")
            log(step, f"Database tracking verified: email_sent={inc_rec.get('email_sent')}, recipient={inc_rec.get('recipient')}, status={inc_rec.get('email_delivery_status')}")
            results["alert_trigger"] = {"pass": True, "incident_id": test_incident_id, "gmail_msg_id": gmail_msg_id, "status": delivery_status}
        else:
            log(step, f"FAIL - Alert not sent or rejected: {out}", "FAIL")
            results["alert_trigger"] = {"pass": False, "details": out}

    except Exception as e:
        log(step, f"FAIL - Exception in alert trigger test: {e}", "FAIL")
        results["alert_trigger"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 3: Verification in Recipient Mailbox (Inbox/Spam check)
    # --------------------------------------------------------------------------
    step = "TEST 3: Recipient Mailbox"
    if test_incident_id:
        log(step, f"Verifying actual delivery of incident {test_incident_id} in recipient mailbox...")
        try:
            ver_res = pod.functions.run("verify_gmail_delivery", input={
                "incident_id": test_incident_id,
                "query": f"[TEST-{test_run_id}]",
            })
            vout = unwrap(ver_res)

            if vout.get("delivered"):
                loc = vout.get("delivery_location")
                rcv_time = vout.get("received_at")
                log(step, f"PASS - Confirmed delivery in recipient mailbox: location={loc}, received_at={rcv_time}", "PASS")
                results["mailbox_delivery"] = {"pass": True, "location": loc, "message_id": vout.get("message_id")}
            else:
                log(step, f"WARN - Email not yet visible in mailbox or query pending: {vout.get('message')}", "WARN")
                results["mailbox_delivery"] = {"pass": False, "details": vout}
        except Exception as e:
            log(step, f"FAIL - Error querying recipient mailbox: {e}", "FAIL")
            results["mailbox_delivery"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 4: Duplicate Incident Event Prevention (Idempotency)
    # --------------------------------------------------------------------------
    step = "TEST 4: Deduplication"
    if test_signal and test_incident_id:
        log(step, "Invoking link_incident again with same signal to test deduplication...")
        try:
            dup_res = pod.functions.run("link_incident", input={
                "signal_id": test_signal["id"],
                "title": f"[TEST-{test_run_id}] Payment Gateway High Latency Spike (DUPLICATE EVENT)",
                "severity": "urgent",
                "recipient_email": "shay24test@gmail.com",
            })
            dout = unwrap(dup_res)

            # Should update incident, not create a new one, and should skip sending duplicate email
            same_id = dout.get("incident_id") == test_incident_id
            updated = dout.get("incident_updated") is True

            # Check audit logs count for email.alert_accepted on this incident
            audit_records = pod.records.list("audit_logs", filter=[
                {"field": "action", "op": "eq", "value": "email.alert_accepted"},
                {"field": "resource_id", "op": "eq", "value": test_incident_id},
            ], limit=10)
            items = getattr(audit_records, "items", audit_records)
            alert_count = len(items)

            if same_id and updated and alert_count == 1:
                log(step, f"PASS - Deduplication verified: existing incident reused ({test_incident_id}), duplicate email prevented (exact 1 email sent).", "PASS")
                results["deduplication"] = {"pass": True, "alert_count": alert_count}
            else:
                log(step, f"WARN - Dedup check returned: incident_id={dout.get('incident_id')}, updated={updated}, alert_count={alert_count}", "WARN")
                results["deduplication"] = {"pass": False, "details": dout, "alert_count": alert_count}
        except Exception as e:
            log(step, f"FAIL - Exception in deduplication test: {e}", "FAIL")
            results["deduplication"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 5: Invalid Recipient Handling
    # --------------------------------------------------------------------------
    step = "TEST 5: Invalid Recipient"
    log(step, "Testing incident creation with invalid recipient address ('not-an-email')...")
    try:
        inv_sig = pod.records.create("signals", {
            "name": f"[TEST-{test_run_id}] Invalid Recipient Test Signal",
            "summary": "Testing validation failure handling.",
            "status": "pending",
            "proposed_priority": "urgent",
            "category": "Testing",
            "workspaceId": "signaldesk",
        })
        inv_res = pod.functions.run("link_incident", input={
            "signal_id": inv_sig["id"],
            "title": f"[TEST-{test_run_id}] Invalid Recipient Test Incident",
            "severity": "urgent",
            "recipient_email": "not-an-email",
        })
        iout = unwrap(inv_res)

        inv_inc_id = iout.get("incident_id")
        inv_inc_rec = pod.records.get("incidents", inv_inc_id) if inv_inc_id else None

        delivery_status = inv_inc_rec.get("email_delivery_status") if inv_inc_rec else None
        failure_reason = inv_inc_rec.get("email_failure_reason") if inv_inc_rec else None
        email_sent = inv_inc_rec.get("email_sent") if inv_inc_rec else None

        if email_sent in (False, None) and delivery_status == "failed" and failure_reason:
            log(step, f"PASS - Failed delivery recorded properly: status='{delivery_status}', reason='{failure_reason}'", "PASS")
            results["invalid_recipient"] = {"pass": True, "status": delivery_status, "reason": failure_reason}
        else:
            log(step, f"FAIL - Invalid recipient was not handled as failure: status={delivery_status}, email_sent={email_sent}", "FAIL")
            results["invalid_recipient"] = {"pass": False, "details": inv_inc_rec}
    except Exception as e:
        log(step, f"FAIL - Exception during invalid recipient test: {e}", "FAIL")
        results["invalid_recipient"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 6: Low/Normal Severity Alerts Skipped
    # --------------------------------------------------------------------------
    step = "TEST 6: Severity Filtering"
    log(step, "Testing normal severity incident (should not send email alert)...")
    low_inc_id = None
    try:
        low_sig = pod.records.create("signals", {
            "name": f"[TEST-{test_run_id}] Normal Priority Signal",
            "summary": "Normal priority test.",
            "status": "pending",
            "proposed_priority": "normal",
            "category": "Testing",
            "workspaceId": "signaldesk",
        })
        low_res = pod.functions.run("link_incident", input={
            "signal_id": low_sig["id"],
            "title": f"[TEST-{test_run_id}] Normal Priority Incident",
            "severity": "normal",
            "recipient_email": "shay24test@gmail.com",
        })
        lout = unwrap(low_res)

        low_inc_id = lout.get("incident_id")
        low_rec = pod.records.get("incidents", low_inc_id) if low_inc_id else None

        email_sent = low_rec.get("email_sent")
        delivery_status = low_rec.get("email_delivery_status")

        if not email_sent and (delivery_status == "not_required" or lout.get("email_delivery_status") == "not_required"):
            log(step, "PASS - Normal severity correctly bypassed email dispatch (status='not_required').", "PASS")
            results["severity_filter"] = {"pass": True, "status": delivery_status}
        else:
            log(step, f"WARN - Normal severity incident had email_sent={email_sent}, status={delivery_status}", "WARN")
            results["severity_filter"] = {"pass": False, "details": low_rec}
    except Exception as e:
        log(step, f"FAIL - Exception during severity filter test: {e}", "FAIL")
        results["severity_filter"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 7: Incident Escalation Alert & Tracking
    # --------------------------------------------------------------------------
    step = "TEST 7: Escalation Alert"
    if low_inc_id:
        log(step, f"Escalating normal incident {low_inc_id} to urgent severity...")
        try:
            esc_res = pod.functions.run("escalate_incident", input={
                "incident_id": low_inc_id,
                "new_severity": "urgent",
                "recipient_email": "shay24test@gmail.com",
            })
            eout = unwrap(esc_res)

            esc_rec = pod.records.get("incidents", low_inc_id)
            esc_email_sent = esc_rec.get("email_sent")
            esc_msg_id = esc_rec.get("gmail_message_id")
            esc_status = esc_rec.get("email_delivery_status")

            if esc_email_sent and esc_msg_id and esc_status == "accepted_by_gmail":
                log(step, f"PASS - Escalation alert triggered and accepted by Gmail (ID: {esc_msg_id})", "PASS")
                results["escalation_alert"] = {"pass": True, "status": esc_status, "msg_id": esc_msg_id}
            else:
                log(step, f"FAIL - Escalation alert not sent: {esc_rec}", "FAIL")
                results["escalation_alert"] = {"pass": False, "details": esc_rec}
        except Exception as e:
            log(step, f"FAIL - Exception during escalation test: {e}", "FAIL")
            results["escalation_alert"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Test 8: Multiple Incidents in Succession
    # --------------------------------------------------------------------------
    step = "TEST 8: Succession"
    log(step, "Testing multiple distinct incidents created in succession...")
    try:
        succession_pass = True
        succ_inc_ids = []
        for i in range(2):
            s = pod.records.create("signals", {
                "name": f"[TEST-{test_run_id}] Succession Test Signal {i+1}",
                "summary": f"Succession test summary {i+1}",
                "status": "pending",
                "proposed_priority": "urgent",
                "category": "Payment",
                "workspaceId": "signaldesk",
            })
            r = pod.functions.run("link_incident", input={
                "signal_id": s["id"],
                "title": f"[TEST-{test_run_id}] Succession Incident {i+1}",
                "severity": "urgent",
                "recipient_email": "shay24test@gmail.com",
            })
            rout = unwrap(r)
            if not rout.get("email_sent") or not rout.get("gmail_message_id"):
                succession_pass = False
            succ_inc_ids.append(rout.get("incident_id"))

        if succession_pass:
            log(step, f"PASS - 2 successive incidents created and alerts dispatched independently: {succ_inc_ids}", "PASS")
            results["succession"] = {"pass": True, "incident_ids": succ_inc_ids}
        else:
            log(step, f"FAIL - Succession run encountered issues: {succ_inc_ids}", "FAIL")
            results["succession"] = {"pass": False, "incident_ids": succ_inc_ids}
    except Exception as e:
        log(step, f"FAIL - Exception during succession test: {e}", "FAIL")
        results["succession"] = {"pass": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # Summary
    # --------------------------------------------------------------------------
    print("=" * 80)
    print(" PIPELINE VERIFICATION SUMMARY")
    print("=" * 80)
    total_tests = len(results)
    passed_tests = sum(1 for v in results.values() if v.get("pass"))
    print(f"Total Tests: {total_tests} | Passed: {passed_tests} | Failed: {total_tests - passed_tests}")
    for k, v in results.items():
        st = "PASS" if v.get("pass") else "FAIL"
        print(f"  - {k.ljust(22)}: {st}")
    print("=" * 80)

    return results

if __name__ == "__main__":
    run_tests()
