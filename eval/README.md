# SignalDesk — agent workflow evaluation and failure analysis

## What was tested

SignalDesk detects recurring customer support issues, builds an evidence cluster, writes a signal via a datastore tool, and can escalate to an engineering incident. The reviewed detector is a heuristic word/synonym/trigram similarity and graph-clustering system; it does not require an LLM API to run. The exercise evaluates tool safety and correctness, not an LLM benchmark.

Base: public repository snapshot identified as commit `899a4d7` (31 October 2026). The original baseline on 26 December recorded **2/6** passes. The expanded evaluation imports the same real JavaScript detection engine before and after the local changes. Node 24; synthetic tickets; mock SDK, notifications and UI callbacks. No live network or customer data.

Run from repository root:

```sh
node eval/SignalDesk_Eval.mjs . --strict > eval/local_results.json
```

## Interactive reviewer sandbox

From the evaluation branch, run `npm run demo:sandbox` (Node 24+, no install) and open http://127.0.0.1:4174. The sandbox calls the same detector through this harness with user-editable synthetic fixtures and optional simulated tool failures. Every run is isolated in a fresh local process; no cloud tokens or external connector calls are made. It shows the engine decision, full trace, mock records and tool requests, and allows exporting JSON. Run `npm run test:sandbox` to verify the local HTTP interface and key guardrail scenarios.

## Results

| Suite | Baseline | Revised |
|---|---:|---:|
| Original six cases | 2/6 | 6/6 |
| Expanded 21-case suite (includes original six) | 6/21 | 21/21 |

The two original controls continue to pass. This is a deliberately targeted regression suite, not an unbiased estimate of accuracy or evidence of production reliability. The baseline and revised JSON include input fixtures, expected and observed result flags, selected tool-call assertions, query filters, pairwise scores, persistence counts, risk and trace stages.

## Three highest-priority failures

### F2 — cross-workspace evidence

**Fixture:** Default workspace ticket A and two identically worded reports in team-b. The baseline lists tickets without a workspace filter when the workspace is the default. The graph merges them with similarity 1.0 and requests a signal and incident.

**Fix:** Apply scope to all detector ticket, signal and incident reads (including the default); verify the trigger and independently filter returned records; reject out-of-workspace legacy signal evidence. Historical risk boosts and deduplication now use scoped records. Missing ownership is not automatically treated as the default workspace.

**Retest:** No signal or incident; additional checks cover a datastore that ignores filters, a foreign trigger, a missing workspace, correct default-workspace evidence and foreign historical data.

**Limit:** This is application-layer defense in the reviewed detector. It does not prove server-enforced tenant isolation across all API paths.

### F1 — approval bypass

**Fixture:** Three matching urgent payment faults, with manager approval configured. Baseline risk 7.8/10 exceeds threshold 6/10 and proceeds directly to `link_incident`.

**Fix:** In automatic detection, when approval is required, create the signal proposal but defer escalation, emit `escalation_pending_approval`, and do not invoke the incident tool or post-incident connector path. Deliberately leave approval to the existing human workflow rather than treating a risk score or mutable UI status as authorization.

**Retest:** Signal requested once, incident tool never invoked, no incident result.

**Limit:** The policy is read from existing client configuration; a trusted server-side policy, permission verification and approval workflow across alternate backend paths still require separate implementation and sandbox verification.

### F4 — negation-blind similarity

**Fixture:** One report says the gateway failed and two explicitly deny failure. Baseline stop words discard “not”, producing similarity 1.0 and a false incident.

**Fix:** Preserve negation tokens and add a narrow fault-denial evidence check before clustering and when scoring pairs. Reject direct denials (including tested contractions) while retaining true failures accompanied by unrelated negation such as “No invoice attached.” Recheck minimum evidence after anchor-neighbor pruning and use the actual filtered evidence.

**Retest:** The explicit-denial cluster no longer creates a signal or incident. Additional tests cover a denied trigger, all-denied reports, contractions, incidental negation and genuine inability to complete checkout.

**Limit:** A finite phrase guard is not general natural-language inference. Mixed or ambiguous clauses can be rejected conservatively; multilingual and domain-specific denials remain future evaluation work.

## Additional failure: F3 — false persistence success

A mock tool returned status failed and a generic job ID rather than a stored signal. The baseline interpreted the ID as a signal and attempted the incident tool. The revised path requires an explicit record ID, successful terminal status, verified persisted record, exact signal evidence and workspace; it no longer uses generic job IDs. Incident results are also checked for persistence and signal/workspace linkage before further actions. Older successful signal responses lacking workspace metadata can be repaired only after exact evidence validation.

Retest: failed signal invokes no downstream incident tool; completed-but-missing and mismatched-workspace records are blocked. The harness also tests failed and phantom incident responses. No retries or transactional rollback are implemented; a real backend may partially persist a side effect before returning a failed response.

## Artifacts

- `baseline_original.md` and `baseline_original.json`: preserved first six-case evaluation and raw output (dated 26 Dec).
- `SignalDesk_Eval.mjs`: expanded harness.
- `baseline_results.json` and `revised_results.json`: executed results of the same expanded harness, identified by SHA-256 source hashes.

No Gmail, Linear, Slack, live datastore, production users or real credentials were used. Full cloud tool authorization, tenant isolation, asynchronous failures, retries, concurrency and real deployment verification remain open. The project owner should rerun the harness, review the code and be prepared to explain the results and trade-offs independently. The change and evaluation were prepared with AI-assisted development.

## Build and reviewer checks

Locally verified: dependency install with the committed lockfile, Vite production build, static preview serving the root document and new synthetic demo fixtures, and strict offline regression command. The old build command referenced a missing post-build script; the revised command runs the working Vite build. A large-bundle warning remains. Frontend behavior with a real Lemma account and connector interactions was not exercised.
