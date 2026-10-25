# Stayledger backend

A local, database-backed claims workflow with deterministic controls. Python 3.12+ standard library and SQLite; no packages, paid services, or API keys required for the demo and tests.

The dashboard calls the local pricing endpoint in `stayledger.pricing_demo`, which defaults to Ollama (`qwen3-vl:8b` for images). It does not yet persist claims or outcomes through the authoritative service; past claims remain in browser storage. Run `ollama pull qwen3-vl:8b`, then `python -m stayledger.pricing_demo` from this directory. `STAYLEDGER_MODEL_PROVIDER=claude` explicitly opts into the Claude API and requires a key. See AGENTS.md for shared and legacy provider settings. No insurers, Airbnb, banks, email services, or OCR are connected. Model providers exist in `stayledger/agents/providers.py` (Ollama by default, Claude opt-in), and the finance agent uses them only to veto a messy bank memo and to propose lessons; tests and the recorded finance demo never call a real model. The server binds only to `127.0.0.1` and is not compatible with the static Sites hosting target without a separate deployment architecture.

## Run the engineering demo

From this directory, use a new database filename each run:

```powershell
python -m stayledger.demo --db demo-01.sqlite --report demo-01.json
python -m stayledger.finance_demo --db finance-01.sqlite --report finance-01.json  # finance agent, recorded model; --live uses the provider
python -m unittest discover -s tests -t . -v
```

`backend-demo-report.json` contains a verified run generated during development. Database files generated during development are in the workspace `work/` directory, not published assets. The demo never resets an existing database.

The demo:

1. Imports a synthetic $1,200 report and eight independently identified evidence records.
2. Records a human ruling excluding $300 of pre-existing damage, citing the historical record.
3. Runs verification and prepares a $900 request with a different approver from the requesting agent.
4. Receives new evidence, invalidating the approval and superseding the unsent packet.
5. Re-runs review, confirms the revised evidence set, and obtains a new approval.
6. Records $700 of agreed recovery without increasing cash.
7. Matches $200 and $500 receipts; rejects a duplicate.
8. Proposes an inventory-documentation policy, evaluates six regression fixtures plus current-case impacts, then activates it with a separate policy owner.
9. Reviews a second case under the new policy: missing inventory now produces an evidence-request draft.
10. Replays the event history, checks projections, checks hashes, and balances receipt journals.

## Architecture and functioning

```text
Authenticated command
  -> Role authorization + idempotency-key check
  -> BEGIN IMMEDIATE transaction
  -> Expected case revision + state/evidence/policy gates
  -> Append event + update projection + local draft outbox/journal
  -> Commit one response atomically

New evidence -> stale verification/approval -> superseded draft -> human re-review
Receipt event -> unique bank ID -> payer allocation check -> balanced receipt journal
Policy proposal -> fixed regression suite + live-case impact -> independent activation
```

All modules live in the `stayledger` package. `domain.py` holds pure verification, projection, amount, and illustrative valuation functions. `service.py` owns transactions, permissions, immutable-by-API history, policy lifecycle and outbox. `server.py` maps authenticated identities to service calls. `fixtures.py` contains labeled synthetic evidence and regression cases.

### Evidence model

Every record has a stable ID, source, kind, observed timestamp, ingestion timestamp, optional claim-item relationship, and SHA-256 content hash. A finding cites the records on which it depends. A hash establishes that the stored text has not changed; it does not establish that a photo, receipt, witness or assertion is genuine.

The prototype consumes structured source assertions. It does not parse arbitrary documents or decide cause from images. Contradictions escalate. Human rulings include an explanation, cited sources and the evidence revision reviewed. New evidence makes older rulings stale. Missing pre-loss photos alone does not automatically deny a claim; alternative evidence may be reviewed.

### State and financial controls

- Explicit verification precedes approval. Missing authority, mitigation assessment, repair estimate or unresolved cause blocks readiness.
- An evidence agent cannot approve. Even a human who generated the verification cannot approve that same proposal.
- A hold blocks advancement. New evidence after settlement preserves the outcome and cash history, marks reassessment required, and prevents further automated receipts until an additional workflow is implemented.
- Settlement is a sourced, externally determined outcome recorded by a finance reviewer. It is not inferred from the estimate.
- Combined payer allocations cannot exceed the approved amount in this MVP. Larger or revised recoveries require an explicit amendment design, not silent overwrites.
- Every amount is an integer number of USD cents. Other currencies are rejected.
- A globally unique bank transaction ID prevents cross-case duplication; idempotency keys safely replay an identical command response. Reusing a key for a different request fails.
- Expected revisions reject stale commands. Concurrent writers are serialized by SQLite transactions.
- Receipts post debit cash / credit recovery clearing. This operational receipt journal is not a complete GAAP/IFRS accounting system or revenue-recognition policy.

### Property-insurance route

The `property_insurance` route requires an explicit human `review_route` against an attached `policy_document`: insured property, effective dates, rental-use provisions, valuation basis, deductible and limit. The loss must fall inside the supplied period. This only establishes reviewed routing context; the insurer still determines coverage. The `host_damage_protection` route has separate allowed payer types and does not inherit an insurance deductible.

The valuation endpoint demonstrates a *hypothetical* policy calculation, including replacement estimate, stated depreciation, repair estimate, deductible, limit and conditional further recovery. It is not universal ACV law and is never automatically used to settle a claim. Actual policy terms and jurisdiction must supply the arithmetic.

Deadlines are deliberately reported as needing route/jurisdiction/terms-version verification. There is no universal 14/30/60-day timer or automated filing. See [research-and-workflow.md](../docs/research-and-workflow.md) for why.

### Learning

Learning here means versioned operating policy, not model training. The supported change is whether inventory documentation is required. Hard authority, cause and estimate controls cannot be weakened through policy proposals. A proposal needs a source case with a human ruling; evaluation stores the exact policy hash, suite version, results and current-case impact. Activation requires a different person from the proposer. Activation invalidates pending approved drafts; settled cases retain their historical outcomes. Rollback requires evaluation of a previously active version. Policy events preserve the proposal/evaluation/activation trail.

## Authenticated local API

Configure long, independently generated tokens in the server environment. Never commit them. This PowerShell example generates tokens in session memory only:

```powershell
function New-LocalToken { [Convert]::ToHexString([System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)) }
$managerToken = New-LocalToken
$agentToken = New-LocalToken
$financeToken = New-LocalToken
$bankToken = New-LocalToken
$feedToken = New-LocalToken
$policyToken = New-LocalToken
$tokenMap = @{}
$tokenMap[$managerToken] = @{actor='maya';role='claims_manager'}
$tokenMap[$agentToken] = @{actor='review-agent';role='evidence_agent'}
$tokenMap[$financeToken] = @{actor='jules';role='finance_reviewer'}
$tokenMap[$bankToken] = @{actor='bank-agent';role='reconciliation_agent'}
$tokenMap[$feedToken] = @{actor='bank-feed';role='bank_feed'}  # may only run import_bank_line
$tokenMap[$policyToken] = @{actor='policy-owner';role='policy_admin'}
$env:STAYLEDGER_TOKENS = $tokenMap | ConvertTo-Json -Compress
python -m stayledger.server --db demo-01.sqlite --port 4181
```

All data endpoints need `Authorization: Bearer <token>`. Command POSTs need `Content-Type: application/json` and an `Idempotency-Key`. The HTTP adapter ignores caller-supplied actor/role fields: identities come from the configured token map. No browser-origin writes or CORS are enabled. Token holders can read this single-organization demo; tenant separation is not implemented. No default credentials or public bind option are provided.

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Unauthenticated process status only |
| `GET /cases` | Current case projections |
| `GET /cases/{id}` | One case and separately derived financial totals |
| `GET /audit` | Accepted/rejected attempts, policy history and draft outbox |
| `GET /integrity` | Event-chain, replay and receipt-journal verification |
| `GET /finance` | Finance overview: sandbox and history, lessons, open escalations, unmatched bank lines, escalations per case |
| `GET /decisions/{id}` | One finance decision (`D-n`): stored trail and plain-language story |
| `GET /close/{id}` | Close summary for one case: agreed, received, fees, outstanding, receipts |
| `GET /lessons/{id}/evaluation` | Fresh replay of one lesson (`L-n`) against past human resolutions |
| `POST /commands` | Authorized, transactional state transition |
| `POST /valuation-scenario` | Explicit hypothetical policy arithmetic |

Command envelope example:

```json
{
  "command": "verify",
  "case_id": "CL-1042",
  "expected_revision": 10,
  "payload": {}
}
```

Read the actual current revision before sending; `10` is illustrative. Valid commands: `create_case`, `add_evidence`, `rule_item`, `review_route`, `verify`, `approve_request`, `hold`, `record_settlement`, `record_receipt`, `propose_policy`, `evaluate_policy`, `activate_policy`, `rollback_policy`, and the finance commands `import_bank_line`, `propose_sandbox`, `activate_sandbox`, `escalate`, `resolve_escalation`, `propose_lesson`, `accept_lesson`. Exact payloads are demonstrated in `stayledger/demo.py`, `stayledger/finance_demo.py`, `stayledger/fixtures.py`, `tests/test_backend.py` and `tests/test_ledger.py`.

## What is and isn't proven

Tests cover transactional replay, restarts, concurrency, stale writes, independent approval, evidence invalidation, policy impact and rollback, currency/amount validation, cross-case receipt duplication, settlement/cash separation, route review, and authenticated HTTP behavior. Six policy fixtures are a small regression suite, not evidence of real-world insurance accuracy.

SQLite triggers prevent event edits through normal writes, and chained hashes detect simple tampering. A database administrator can defeat these controls by rewriting the database; there is no external hash anchor or WORM storage. Local tokens are not enterprise IAM. The stdlib HTTP adapter is for development, not an Internet-facing production service.

Outstanding production work: real document ingestion and grounded model extraction; attachment object storage and authenticity review; externally verified source connectors; coverage/deadline configuration by terms version; background delivery/retry workers; settlement amendments and reversals; tenant-scoped authorization; deployment, monitoring and backups. The outbox intentionally has no sender.

## SpacetimeDB real-time projection

Every case event now queues a minimal snapshot in the same transaction. `stayledger/spacetime_relay.py` leases and delivers pending snapshots with retry backoff; the SpacetimeDB module rejects unauthorized or conflicting writes and exposes caller-scoped views. Financial commands remain here. See [SpacetimeDB setup and verification](../spacetimedb/README.md). The transport is implemented but no live SpacetimeDB server or client subscription has been connected.

Run all backend checks with `python -m unittest discover -s tests -t .`. This includes the relay's atomic queue, retry and crash-recovery tests. Communication drafts remain unsent; the sync relay only sends case summaries to its explicitly configured database.
