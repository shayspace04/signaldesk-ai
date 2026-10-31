import client, { ORG_ID, GMAIL_AUTH_CONFIG, ALERT_RECIPIENT } from "@/lib/lemmaClient";
import { createOrUpdateLinearIssue } from "@/lib/engineeringHandoff";

const EMAIL_REGEX = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/**
 * Run Gmail incident alert workflow.
 * Distinguishes:
 * - pending: queued / in progress
 * - accepted_by_gmail: Gmail API accepted send request (message ID assigned)
 * - delivered: verified in recipient mailbox (inbox or spam)
 * - failed: error returned or invalid recipient
 * - retry_required: transient error occurred, eligible for retry
 */
export async function runGmailAlert(incident, options = {}) {
  const sev = (incident.severity || "").toLowerCase();
  if (sev !== "high" && sev !== "urgent") {
    return { status: "skipped", reason: `severity ${sev} does not require alert` };
  }

  // Deduplication: prevent duplicate emails for same incident
  const alreadyHandled =
    !options.isRetry &&
    (incident.email_sent ||
      incident.email_delivery_status === "accepted_by_gmail" ||
      incident.email_delivery_status === "delivered");

  if (alreadyHandled) {
    return {
      status: "skipped",
      reason: "alert already sent",
      messageId: incident.gmail_message_id,
      deliveryStatus: incident.email_delivery_status || "accepted_by_gmail",
    };
  }

  const workspaceId = incident.workspaceId || "signaldesk";
  const workspaceName = incident.workspaceName || "SignalDesk";
  const recipient = (incident.recipient || ALERT_RECIPIENT || "").trim();

  // Validate recipient
  if (!recipient || !EMAIL_REGEX.test(recipient)) {
    const errorMsg = `Invalid or missing recipient address: "${recipient}"`;
    await client.records.update("incidents", incident.id, {
      email_sent: false,
      email_delivery_status: "failed",
      email_failure_reason: errorMsg,
      recipient,
    }).catch(() => {});

    await client.records.create("audit_logs", {
      id: crypto.randomUUID(),
      action: "email.alert_failed",
      actor_type: "system",
      resource_type: "incident",
      resource_id: incident.id,
      details: {
        incident_id: incident.id,
        recipient,
        notification_type: "incident_alert",
        severity: sev,
        delivery_status: "failed",
        failure_reason: errorMsg,
        retry_status: "none",
      },
      workspaceId,
      workspaceName,
    }).catch(() => {});

    return { status: "failed", error: errorMsg, deliveryStatus: "failed" };
  }

  const subject = `[${sev.toUpperCase()}] ${incident.title || "Incident Alert"}`;
  const nowIso = new Date().toISOString();

  // Optimistically mark as sending
  await client.records.update("incidents", incident.id, {
    email_delivery_status: "sending",
    recipient,
    email_subject: subject,
  }).catch(() => {});

  try {
    const body = [
      `🚨 ${sev.toUpperCase()} INCIDENT ALERT`,
      ``,
      `Incident ID: ${incident.id}`,
      `Incident: ${incident.title || "Untitled"}`,
      `Severity: ${sev}`,
      `Workspace: ${workspaceName} (${workspaceId})`,
      `Time Detected: ${incident.opened_at || nowIso}`,
      `Dashboard: ${window.location.origin}/incidents`,
      incident.summary ? `\nSummary: ${incident.summary}` : "",
      incident.description ? `\nDescription: ${incident.description}` : "",
    ].filter(Boolean).join("\n");

    const raw = await client.connectors.operations.execute(
      { organizationId: ORG_ID, authConfigName: GMAIL_AUTH_CONFIG },
      "GMAIL_SEND_EMAIL",
      {
        recipient_email: recipient,
        subject,
        body,
      },
    );

    const opResult = raw?.result || {};
    const error = opResult.error;
    const isSuccessful = opResult.successful !== false && !error;

    if (!isSuccessful) {
      const failureReason = error || "Gmail API accepted request but returned unsuccessful status";
      await client.records.update("incidents", incident.id, {
        email_sent: false,
        email_delivery_status: "failed",
        email_failure_reason: failureReason,
        email_retry_status: "none",
        recipient,
        email_subject: subject,
      }).catch(() => {});

      await client.records.create("audit_logs", {
        id: crypto.randomUUID(),
        action: "email.alert_failed",
        actor_type: "system",
        resource_type: "incident",
        resource_id: incident.id,
        details: {
          incident_id: incident.id,
          recipient,
          notification_type: "incident_alert",
          subject,
          sending_timestamp: nowIso,
          provider_response: opResult,
          delivery_status: "failed",
          failure_reason: failureReason,
          retry_status: "none",
          severity: sev,
        },
        workspaceId,
        workspaceName,
      }).catch(() => {});

      return { status: "failed", error: failureReason, deliveryStatus: "failed" };
    }

    // Extract Gmail message ID
    const gmailMessageId =
      opResult.id ||
      opResult.messageId ||
      opResult.message_id ||
      opResult.data?.id ||
      opResult.threadId ||
      null;

    // Status is 'accepted_by_gmail' — delivery confirmation is checked separately
    await client.records.update("incidents", incident.id, {
      email_sent: true,
      email_sent_at: nowIso,
      email_delivery_status: "accepted_by_gmail",
      gmail_message_id: gmailMessageId,
      recipient,
      email_subject: subject,
      email_failure_reason: null,
      email_retry_status: "none",
    }).catch(e => console.error(`[gmail] persist failed for ${incident.id}:`, e?.message || e));

    await client.records.create("audit_logs", {
      id: crypto.randomUUID(),
      action: "email.alert_accepted",
      actor_type: "system",
      resource_type: "incident",
      resource_id: incident.id,
      details: {
        incident_id: incident.id,
        recipient,
        notification_type: "incident_alert",
        subject,
        sending_timestamp: nowIso,
        provider_response: { id: gmailMessageId, display_url: opResult.display_url },
        delivery_status: "accepted_by_gmail",
        failure_reason: null,
        retry_status: "none",
        severity: sev,
        name: incident.title,
        gmail_message_id: gmailMessageId,
      },
      workspaceId,
      workspaceName,
    }).catch(() => {});

    return {
      status: "accepted_by_gmail",
      deliveryStatus: "accepted_by_gmail",
      details: { recipient, messageId: gmailMessageId, subject, sendingTimestamp: nowIso },
    };
  } catch (err) {
    const errMsg = err?.message || String(err);
    const isTransient = /rate|timeout|50\d|network|connection/i.test(errMsg);
    const deliveryStatus = isTransient ? "retry_required" : "failed";
    const retryStatus = isTransient ? "retry_required" : "exhausted";

    await client.records.update("incidents", incident.id, {
      email_sent: false,
      email_delivery_status: deliveryStatus,
      email_failure_reason: errMsg,
      email_retry_status: retryStatus,
      recipient,
      email_subject: subject,
    }).catch(() => {});

    await client.records.create("audit_logs", {
      id: crypto.randomUUID(),
      action: "email.alert_failed",
      actor_type: "system",
      resource_type: "incident",
      resource_id: incident.id,
      details: {
        incident_id: incident.id,
        recipient,
        notification_type: "incident_alert",
        subject,
        sending_timestamp: nowIso,
        provider_response: {},
        delivery_status: deliveryStatus,
        failure_reason: errMsg,
        retry_status: retryStatus,
        severity: sev,
      },
      workspaceId,
      workspaceName,
    }).catch(() => {});

    console.error(`[gmail] connector FAILED for ${incident.id}:`, errMsg);
    return { status: "failed", deliveryStatus, error: errMsg, retryStatus };
  }
}

/**
 * Verify actual delivery of an incident alert by querying recipient mailbox.
 */
export async function verifyIncidentDelivery(incidentId) {
  try {
    const raw = await client.functions.run("verify_gmail_delivery", {
      input: { incident_id: incidentId },
    });
    const result = raw?.output_data || raw?.output || raw;
    return result;
  } catch (err) {
    return { delivered: false, error: err?.message || String(err) };
  }
}

/**
 * Retry an incident alert after failure.
 */
export async function retryGmailAlert(incident) {
  const currentRetries = incident.email_retry_count || 0;
  await client.records.update("incidents", incident.id, {
    email_delivery_status: "sending",
    email_retry_count: currentRetries + 1,
    email_retry_status: "retrying",
  }).catch(() => {});

  const result = await runGmailAlert(incident, { isRetry: true });
  return result;
}

export async function syncToLinear(incidentId) {
  console.log(`[linear] sync invoked for incident ${incidentId}`);
  try {
    const result = await createOrUpdateLinearIssue(incidentId);
    return { status: "synced", ...result };
  } catch (err) {
    console.error(`[linear] ERROR for ${incidentId}:`, err?.message || err);
    return { status: "error", error: err?.message || "Unable to create Linear issue" };
  }
}

export async function runFullWorkflow(incident) {
  const gmailResult = await runGmailAlert(incident);
  const linearPromise = syncToLinear(incident.id);
  const linearResult = await linearPromise;
  return { gmail: gmailResult, linear: linearResult };
}

export async function escalateIncident(incident, newSeverity) {
  if (!incident || newSeverity === incident.severity) {
    return { status: "skipped", reason: "already at this severity" };
  }

  const raw = await client.functions.run("escalate_incident", {
    input: {
      incident_id: incident.id,
      new_severity: newSeverity,
      workspace_name: incident.workspaceName || incident.workspaceId || "",
      dashboard_link: `${window.location.origin}/incidents`,
      recipient_email: incident.recipient || ALERT_RECIPIENT,
    },
  });
  const result = raw.output_data || raw.output || raw;

  const updates = { severity: newSeverity };
  const emailAccepted = result.email_sent || result.email_delivery_status === "accepted_by_gmail";

  if (emailAccepted) {
    updates.email_sent = true;
    updates.email_delivery_status = "accepted_by_gmail";
    if (result.gmail_message_id) updates.gmail_message_id = result.gmail_message_id;
  } else if (result.email_delivery_status) {
    updates.email_delivery_status = result.email_delivery_status;
    if (result.failure_reason) updates.email_failure_reason = result.failure_reason;
  }

  await client.records.update("incidents", incident.id, updates).catch(() => {});

  let gmailResult = null;
  // If backend didn't handle email alert (e.g. server-side connector was skipped), handle from client
  if ((newSeverity === "urgent" || newSeverity === "high") && !emailAccepted && !result.email_delivery_status) {
    gmailResult = await runGmailAlert({
      ...incident,
      severity: newSeverity,
      email_sent: false,
    });
  }

  const linearPromise = syncToLinear(incident.id);

  return {
    status: "escalated",
    emailConfirmed: !!(emailAccepted || gmailResult?.status === "accepted_by_gmail"),
    deliveryStatus: updates.email_delivery_status || gmailResult?.deliveryStatus || "none",
    updates,
    linear: linearPromise,
  };
}
