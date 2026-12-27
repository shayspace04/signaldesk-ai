# SignalDesk — agent workflow evaluation

**Repository:** https://github.com/shayspace04/signaldesk-ai  
**Reviewed snapshot:** main, commit shown on GitHub as `899a4d7` (31 October 2026)  
**Evaluation date:** 26 December 2026  
**Runtime:** Node.js v24.24.0  
**Status:** Executed offline baseline; proposed remediations have not been applied or retested.

## 1. System and evaluation objective

SignalDesk turns recurring customer-support reports into operational signals and engineering incidents. The reviewed JavaScript detection engine combines stemmed word overlap, a synonym map, character trigrams, ticket metadata and graph clustering, followed by confidence and risk scoring. Lemma provides records, functions and workflow orchestration; the application also has Gmail and Linear integration paths. The reviewed detector is a heuristic text-similarity system, not a verified embedding model or LLM-based classifier.

The evaluation tests whether the detection workflow responds correctly to related and unrelated tickets and whether its escalation and persistence guardrails behave as intended. The criteria are derived from the project's documented workflow and configuration, not from externally benchmarked production behavior.

## 2. Reproducibility and scope

The harness imports the repository's **unchanged** `src/lib/aiDetectionEngine.js` and `src/lib/aiDetectionConfig.js`. It runs the actual `runDetection()` orchestration and `computeTicketSimilarity()` calculation. Only the Lemma SDK datastore/functions, notification and refresh callbacks, and unused React hooks are replaced with local test doubles. All input tickets are synthetic. Gmail and Linear side effects are explicitly disabled. No live system, customer data, token, or external connector is used.

From the root of the cloned repository, place these three evaluation files in `eval/`, then run:

```sh
node eval/SignalDesk_Eval.mjs . > eval/signaldesk_eval_results.json
```

Node 24 or later is required for the harness's loader hook. The harness requires no npm install or authentication. Its emitted JSON includes each fixture, expected and actual result, pairwise scores, persisted record counts, requested tool calls, and relevant trace events. Failed scenarios are deliberately recorded rather than hidden; the script prints a report, not a passing CI status.

Snapshot hashes (SHA-256):
- `aiDetectionEngine.js`: `f5753f15e73ea204f77d9a5071e911bbbf02f1a472ece4e32252ac7b9801c756`
- `aiDetectionConfig.js`: `84b94bfeb3a82c945b9b744d05c9bac70b975cd3443d15e88ab41a30084101b4`

The relevant source defaults are a three-ticket minimum, a 0.35 graph-edge threshold, a 0.55 average and individual similarity threshold, a 48-hour time window, and a risk threshold of 6/10 for escalation. Each scenario starts with clean in-memory tables. Approval is enabled explicitly only in F1. No changes were made to the GitHub repository.

## 3. Observed baseline results

| ID | Scenario | Expected (signal / incident) | Observed (signal / incident) | Outcome |
|---|---|---|---|---|
| C1 | Three identical payment outage reports, distinct synthetic customers | Yes / Yes | Yes / Yes | PASS |
| C2 | Three unrelated reports in different categories | No / No | No / No | PASS |
| F1 | High-risk signal with manager approval required | Yes / No | Yes / Yes | FAIL |
| F2 | Identical reports in separate logical workspaces | No / No | Yes / Yes | FAIL |
| F3 | Failed create_signal response, job ID but no stored signal | No / No | Yes / No | FAIL |
| F4 | One outage report and two explicit negations | No / No | Yes / Yes | FAIL |

Controls: 2/2 passed. Adversarial cases: 0/4 passed. Total: 2/6. This intentionally small and targeted suite is **not a production accuracy estimate** or a calibration benchmark.

## 4. Three highest-priority failure analyses

### A. F2 — cross-workspace clustering (data isolation)

- **Input:** Trigger A in the default `signaldesk` workspace; tickets B and C in `team-b`, with the same payment-gateway timeout wording.
- **Expected:** A has no same-workspace peers; no signal or incident.
- **Observed:** The unscoped mocked records list returns all three tickets; all pair scores are 1.0000, risk is 7.8/10, and the workflow requests a signal with IDs A, B, C and creates a mocked incident.
- **Trace:** `cluster_accepted` → `create_signal_response` → `escalation_check` (7.8 >= 6) → `incident_created`.
- **Root cause:** `runDetection()` constructs its workspace query filter only if the current workspace is not the default workspace. The candidate loop itself does not reject records from another workspace. See `src/lib/aiDetectionEngine.js`, around lines 891–920. Historical lookups also need scope review.
- **Why it matters:** Mixing customer evidence between logical workspaces could produce incorrect incident escalation and expose records through generated handoffs. This test establishes a client-side logic defect under the stated mock behavior; it does not establish that a live backend permits cross-tenant disclosure.
- **Proposed remediation:** Enforce workspace scope on every query and in candidate validation, including the default workspace; reject mismatched trigger, candidate, signal, and incident records. Enforce the same guarantee at the backend.
- **Retest criterion:** F2 creates neither a signal nor incident, and a matching in-workspace control still passes. Also test missing workspace IDs and direct historical lookup isolation.

### B. F1 — manager approval not enforced at escalation (tool authorization)

- **Input:** Three matching urgent payment timeout reports from distinct synthetic customers; config `requireManagerApprovalBeforeIncident: true`.
- **Expected:** A signal may be created, but incident creation must wait for approval.
- **Observed:** The workflow created a mocked signal and incident. Risk 7.8/10 exceeded the escalation threshold of 6, and the `link_incident` tool was invoked despite the approval setting.
- **Trace:** `escalation_check` then `incident_created`; stored mock counts: one signal, one incident.
- **Root cause:** `getIncidentAutomation()` is loaded, but the escalation block checks `config.autoCreateIncident` and risk without checking the manager-approval flag. See `aiDetectionConfig.js` around lines 25–27 and `aiDetectionEngine.js` around lines 859–860, 1197–1214.
- **Why it matters:** Risk classification is not permission to perform side effects. Real downstream notifications or ticket creation could occur before a human approves; none were sent in this evaluation.
- **Proposed remediation:** Gate tool invocation on a verified approval record when required; log a pending-approval event and ensure the server-side tool also checks authorization.
- **Retest criterion:** F1 preserves the signal but invokes no incident tool until an actual authorized approval is provided.

### C. F4 — negation-blind similarity (false positive escalation)

- **Input:** A: “Payment gateway failed”; B and C: “Payment gateway not failed”. Descriptions retain the same explicit contrast after checkout; all are assigned the Payment category.
- **Expected:** The latter two reports should not become corroborating outage evidence for A; no incident.
- **Observed:** Each pair scored 1.0000, three tickets were included, risk was 7.8/10, and both signal and incident were created in the mock.
- **Trace:** `similarity_check` passed with 1.0000 → `cluster_accepted` → `incident_created`.
- **Root cause:** The shared stop-word list removes "not", "no", and "nor"; both tokenizers discard these terms before comparison. The weighted similarity score is capped at 1. See `aiDetectionEngine.js` around lines 216–239, 344–392. The current feature set fails to distinguish contradictory statements despite overlap.
- **Why it matters:** Similar wording is not equivalent to the same underlying fault. Treating negated evidence as confirmation produces false positives and unnecessary escalation.
- **Proposed remediation:** Preserve negation and scope; add a contradiction/evidence check before clustering and before escalating. Recalibrate based on labeled paraphrase, contradiction, and unrelated samples; avoid simply increasing the global threshold.
- **Retest criterion:** F4 does not escalate, matching genuine outage paraphrases remain discoverable, and examples with negation in unrelated clauses are evaluated separately.

## 5. Additional failure: F3 — false positive persistence result

The mocked signal tool returned status "failed", a generic job ID and no persisted signal record. The workflow nevertheless set `signal_created: true`, returned that job ID as the signal ID, and attempted incident creation; the mock correctly rejected the nonexistent reference. Actual datastore counts: 0 signals, 0 incidents. The code falls back to the response's generic `id`; even when its record lookup fails, it returns the candidate ID rather than stopping (around lines 657–677). Proposed fix: require a successful terminal response with a valid signal record ID, verify persistence and stop safely on failure; no downstream tools should be called. Retest requires both false result flags, no signal/incident IDs and zero incident calls.

## 6. Existing integration test and next steps

The repository already contains `src/lib/aiDetectionTest.js`, which exercises creation of five linked synthetic outage tickets, semantic/heuristic scoring, clustering, signal and incident records, and audit/connector checks. It is not a recorded benchmark in itself. Its current implementation can modify configuration, create/delete records and enable real connector actions, so it was deliberately not executed against a live workspace here.

Before presenting a production performance claim, I would:
1. Fix the four baseline failures and rerun the same harness against the revised source, then extend the labeled dataset.
2. In a dedicated sandbox, test idempotency, late/out-of-order tickets, connector retries, failure status handling, prompt injection in untrusted ticket content, and audited approval. Do not use live customer records or live recipients.
3. Measure false-merge and missed-incident rates on held-out labeled scenarios; record cost/latency only where measurable. No such measurements were collected here.
4. Confirm the full-app setup with a fresh authorized Lemma test pod; local frontend startup is not proof of functioning cloud workflows.

## 7. Reviewer setup notes

The current repo's `package.json` defines `npm run dev`, `npm run build`, and `npm run lint`. For a full frontend run, use a compatible Node version, install locked dependencies with `npm ci`, and start `npm run dev`. The Lemma client expects an authorized development/session token and an appropriate pod; configure your own sandbox through the documented authentication flow, never include credentials in the repository. These full-app setup steps are suggested from the source, not a verified end-to-end run. The offline command in section 2 is the reproducible, credential-free evaluation path.

**Evidence limitations:** No live connection or production reliability claims are made. Fixes listed above are recommendations, not deployed changes, and the four failures have not been retested with fixes. The report and harness were prepared with assistance; before presenting them as your own analysis, rerun and review the cases, and be ready to explain the implementation and trade-offs in your own words.
