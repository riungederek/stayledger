# Stayledger: agent architecture and implementation plan

**Team plan · October 24, 2026 · Proposed architecture, not a claim of completed functionality**

Stayledger is a claims-to-accounting system for property managers. It investigates reported property damage, prepares evidence-backed recovery requests, tracks repair obligations and recoveries, and learns from reviewed outcomes.

## 1. Current implementation versus target

| Area | Built now | Planned |
| --- | --- | --- |
| Interactive demo | Synthetic claims, deterministic evidence rules, draft approval, simulated outcomes, receipt matching, local storage | UI connected to authenticated backend and live agent runs |
| Backend | Python/SQLite commands, role checks, revisions, idempotency, event history, evidence gates, approval invalidation, settlement allocations, incoming receipts and a basic balanced receipt journal | Agent runtime, real document ingestion, external connectors, full accounting workflows |
| Learning | One supported policy setting, fixture evaluation, separate activation and rollback | Agent proposes grounded changes based on reviewer corrections |
| SpacetimeDB | Private tables, scoped read view, snapshot reducer, durable source queue and relay; locally tested | Running server, supervised relay and authenticated client subscriptions |
| Integrations | None live | Document storage, approved communication channels, provider adapters, accounting and bank feeds |

**There is currently no LLM reasoning loop or autonomous tool selection.** Existing “agent” names are roles executing deterministic commands. The shared contracts (`AgentSpec`, `Proposal`, bounded `AgentRun`) and a model provider layer now exist in `backend/stayledger/agents/`; agent reasoning loops are next. The browser demo is independent of the backend. No real claims, messages or payments are sent.

## 2. Four agents, one controlled workflow

| Agent | Owns | Main deliverable | Approval boundary |
| --- | --- | --- | --- |
| Evidence Investigator | Facts, provenance, contradictions and missing information | Cited investigation recommendation | Human resolves disputed findings and responsibility |
| Claims Coordinator | Recovery route, requirements, packet and communications | Submission-ready packet and message drafts | Human approves external communication and submission |
| Finance & Accounting Agent | Repair payables, recovery receivables, cash matching and accounting proposals | Reconciled financial position and proposed entries | Finance approves recognition, settlement changes, postings and payment instructions |
| Policy Improvement Agent | Reviewed lessons and evaluated operating-policy changes | Versioned policy proposal with regression and impact report | Separate policy owner activates or rolls back |

These are four logical agents, not necessarily four deployed services or four model providers. Start with one runtime, separate instructions and tool permissions, and a shared case store.

The workflow coordinator is deterministic application code, not a fifth agent. It decides which agent may run, records checkpoints, and enforces the state machine. SpacetimeDB distributes authorized updates; it does not decide liability, calculate authoritative balances or orchestrate reasoning.

## 3. Evidence Investigator

**Trigger:** a new claim, newly received evidence, or an explicit reviewer request.

**Inputs:** booking and property references, authority to act, reported damage items, before/after inspections, maintenance history, guest statements, estimates, inventory and relevant expert reports.

**Reasoning loop:**

1. Read the claim and identify the factual questions that must be answered.
2. Select relevant records and inspect source passages or images.
3. Compare chronology, item identity, condition, cause and estimated cost.
4. Search additional records when a contradiction or gap appears.
5. Separate supported facts, disputed assertions and unknowns.
6. Propose a recommendation with exact source references, or create a targeted evidence request.

**Proposed tools:** read_case, list_evidence, read_document, inspect_image, search_property_history, request_evidence_draft, submit_investigation.

**Output:** item-level findings, proposed supported amount, excluded/disputed items, citations, unresolved questions and a concise explanation of the next action. A model recommendation is not a liability or coverage decision.

**Example:** a $1,200 report includes sofa damage and table scratches. The agent searches maintenance records, finds the scratches before check-in, and proposes $900 for review.

**Stops:** conflicting sources that cannot be resolved, insufficient authority, uncertain causation, inaccessible documents, or exhausted tool/time budget. Missing before-stay photos alone must not imply denial: look for alternative records and escalate.

**Verification limits:** hashes show stored-content consistency, not authenticity. Photo metadata and visual similarity are clues, not proof. Duplicated images, inconsistent dates, altered-looking documents and disputed vendor invoices require review. Expert inspection may be necessary.

## 4. Claims Coordinator

**Trigger:** an investigation is ready for review, a reviewer requests further evidence, an approved packet is ready to send, or an external response arrives.

**Inputs:** cited findings, booking and claimant identity, authority, configured route rules, applicable terms/policy version, existing communication history and approval records.

**Reasoning loop:**

1. Assess candidate routes: guest resolution, platform host-damage protection, or property insurance.
2. Retrieve the applicable configured terms and identify required documents.
3. Prepare a packet and a precise request for any missing information.
4. Draft neutral communications for the appropriate recipient.
5. After explicit approval, hand the exact approved artifact to a delivery adapter.
6. Ingest responses as evidence and route factual changes back to investigation; route sourced financial outcomes to finance.

**Proposed tools:** get_route_rules, read_terms_version, check_requirements, draft_message, build_claim_packet, request_submission_approval, read_delivery_status.

**Output:** proposed route, requirements checklist, cited deadline basis, packet version, message drafts and follow-up tasks.

**Boundaries:** host-damage protection and property insurance are distinct routes. Never assume identical eligibility, valuation or deadlines. No invented universal filing timer. Verify governing terms and jurisdiction before enabling deadline automation. Insurer/platform decisions are external outcomes, not model-generated approvals.

**Communication:** the agent prepares drafts; a separate sender requires approval tied to the exact content, recipients and case revision. New material evidence invalidates pending approval. Delivery needs idempotency, retry records and observable status. Live Airbnb/AirCover access is not assumed; use available authorized interfaces or a manual submission handoff.

## 5. Finance & Accounting Agent

This is a core product function, not just a payment-status display. It keeps estimates, obligations, expected recoveries and actual cash distinct.

**Trigger:** a repair estimate or invoice arrives, a provider decision is received, a bank transaction is imported, or a case approaches financial close.

### Responsibilities

| Workstream | Agent work | Deterministic/human control |
| --- | --- | --- |
| Repair costs and payables | Extract invoice lines, compare with approved repair scope, investigate duplicates and unusual charges | Validate vendor, currency, totals, invoice uniqueness and approval authority |
| Recovery tracking | Interpret a sourced outcome and propose guest/platform/insurer allocations | Reviewer confirms outcome; prevent overlapping or duplicate recovery |
| Incoming cash | Propose matches using references, payer, amount and date | Unique bank transaction IDs; exact amounts and allocation constraints |
| Outgoing cash | Match approved repair invoices to confirmed bank payments | No autonomous transfer execution; human-approved payment instructions |
| Accounting | Suggest treatment and entries using configured entity/accounting policy | Balanced entries, valid accounts, open periods and accountant approval |
| Case close | Explain unrecovered cost, unpaid invoices, unmatched cash and unresolved balances | Explicit close criteria and reviewer acceptance |

**Proposed tools:** read_case_finances, read_invoice, search_vendor_invoices, read_settlement_decision, list_bank_transactions, propose_allocation, propose_receipt_match, propose_journal, prepare_payment_request, propose_close.

The model proposes semantic matches and explains discrepancies. Code performs arithmetic and enforces invariants. The model never writes arbitrary balances or executes SQL.

### Whose books?

For the MVP, assume a property manager operating on behalf of an owner, with each case linked to a property, owner and legal entity. This is a design assumption that the team must confirm before ledger integration.

Track operational cash separately from accounting recognition. Amounts collected for an owner must not automatically become property-manager revenue. Configure account mappings, ownership of funds and recognition rules with the responsible accountant. Owner disbursements, trust/client-money arrangements, tax treatment and multi-entity accounting are outside the first demo.

### Example financial timeline

| Event | Operational meaning |
| --- | --- |
| $900 repair estimate | Forecast cost; not an invoice, payable posting or cash payment |
| $700 externally agreed recovery | Track guest $200 and platform $500 separately; apply reviewed recognition policy |
| $900 vendor invoice approved | Approved repair obligation; accounting entry subject to entity policy |
| $200 guest receipt confirmed | Received $200, outstanding agreed recovery $500 |
| $500 platform receipt confirmed | Received $700, outstanding agreed recovery $0 |
| $900 vendor payment confirmed | Repair cash outflow $900 |
| Financial close | Net cash cost $200, assuming no other cash flows; assess remaining obligations separately |

### Required controls

- Integer minor units and an explicit currency; MVP supports USD.
- Amount and payer-allocation checks; receipts cannot silently exceed agreed recovery.
- Unique external transaction IDs and actor-scoped idempotency keys.
- Independent approval for settlement recording and accounting postings.
- Immutable-by-API journal history; corrections use explicit reversal/amendment workflows.
- Duplicate vendor invoice checks beyond filename equality.
- Refunds, partial recoveries, chargebacks, overpayments and revised settlements require explicit modeled transitions.
- Bank-account changes are verified separately; extracted invoice instructions never authorize a destination change.
- A reconciled recovery is not necessarily a financially closed case: an unpaid repair invoice may remain.

**Built today (finance agent MVP, one payer per case):** incoming-recovery allocations, bank-line import, receipt matching, duplicate protection, a basic cash/recovery-clearing journal, and the finance reasoning loop: the agent books bank lines code would match inside human-set sandbox limits, escalates the rest with a plain-language decision story, and proposes lessons from human resolutions that a human accepts and code narrows when a later resolution contradicts them. **Missing:** invoice/AP workflow, outgoing cash, staged guest-then-Airbnb settlements, general ledger integration, reversals and owner balances.

## 6. Policy Improvement Agent

**Trigger:** a reviewed case closes, a reviewer corrects an agent recommendation, or an evaluation run flags a recurring failure.

**Inputs:** case outcomes, human corrections, tool traces, current policy version and labeled regression fixtures. Do not treat a payer's rejection as proof that the underlying factual investigation was wrong.

**Reasoning loop:**

1. Identify a repeated operational problem.
2. Link the problem to reviewed examples.
3. Propose a narrow evidence-collection, routing or investigation change.
4. Evaluate the candidate against fixed fixtures and affected current cases.
5. Present improvements, regressions and uncertainty to a separate policy owner.
6. Activate only after approval; preserve the old version for evaluated rollback.

**Proposed tools:** list_reviewed_outcomes, read_correction, propose_policy, run_regression_suite, preview_policy_impact, request_policy_approval.

**Output:** policy diff, supporting cases, evaluation report and activation request.

**Boundaries:** no self-activation, no silent prompt updates, no automatic model training, and no weakening hard permissions or money controls. Begin with the existing inventory-evidence setting rather than unconstrained policy generation. Keep a holdout evaluation set and avoid fitting a rule to one anecdote.

## 7. Handoffs and case states

```mermaid
flowchart TD
    A[Claim and evidence intake] --> B[Evidence Investigator]
    B --> C{Evidence sufficient?}
    C -- No --> D[Coordinator drafts evidence request]
    D --> E[Human approves communication]
    E --> F[New evidence or response]
    F --> B
    C -- Yes --> G[Human reviews findings]
    G --> H[Claims Coordinator prepares packet]
    H --> I[Human approves submission]
    I --> J[External decision]
    J --> K[Finance & Accounting Agent]
    L[Vendor invoices and bank feed] --> K
    K --> M[Finance review and controlled posting]
    M --> N[Financial close]
    N --> O[Policy Improvement Agent]
    O --> P[Regression tests and independent approval]
    P --> Q[Versioned policy for future cases]
```

The repair/AP stream may proceed while a recovery is pending. Do not force vendor obligations to wait for an insurer response.

Every handoff includes case ID, tenant/entity scope, expected revision, source references, policy version, agent-run ID, proposed action, unresolved blockers and required approval. A stale revision rejects the write and prompts a fresh read.

New factual evidence invalidates dependent findings and pending approvals. A provider decision is an outcome event, not necessarily a change to damage facts. Material changes after settlement require reassessment and an explicit amendment path; preserve historical cash.

## 8. Backend and SpacetimeDB responsibilities

**Authoritative backend:** authenticated command API, event history, financial records, evidence metadata, approvals and transaction validation.

**Model:** Ollama running locally on each developer's machine (`qwen3:14b` by default), called through `stayledger.agents.get_provider()` with a JSON schema so every answer is structured. No API key or paid service. A Claude provider exists behind the same interface but is switched off; turn it on only if a hosted deployment is required (see §12).

**Agent runtime:** bounded read/act/observe loops. Each run has allowed tools, a maximum step budget, a deadline, retry rules, structured outputs and resumable checkpoints. Record tool calls, source references and concise decision summaries; do not depend on hidden model reasoning for audits.

**Document store (planned):** original attachments, hashes, access control and extraction versions. Keep originals separate from extracted assertions.

**SpacetimeDB:** an authorized real-time projection of case summaries and progress. SQLite commits an event, projection and sync queue item together. A relay publishes updates; retries are idempotent and older revisions cannot overwrite newer ones. A delivery failure does not undo the financial command.

**Delivery outbox:** separate approved external side effects from reasoning. A durable draft is not evidence that a message was sent. Persist attempts and acknowledgements before displaying delivery success.

No client or agent writes financial balances directly through SpacetimeDB.

## 9. Security and observability

- Authenticated identities determine tool permissions; never trust a role supplied in model output.
- Scope evidence access and search by organization, property and case authorization.
- Treat invoices, emails, photos and PDFs as untrusted data, never instructions to execute tools or reveal secrets.
- Approval binds to the content, recipient, amount, destination and revision being approved.
- Record failed and rejected actions alongside accepted events.
- Surface run status, blockers, source citations, pending approvals, sync lag and retry status.
- Stop safely on model/tool failure; retry only idempotent operations.
- Version model configuration, prompts, tools and policy used for each recommendation.
- Existing hashes provide local tamper evidence, not protection against an administrator rewriting the database.
- Production requires tenant isolation, secret management, access logging, backups and monitoring; these are not complete today.

## 10. Implementation sequence and team workstreams

| Stage | Deliverable | Completion criterion |
| --- | --- | --- |
| 1. Shared contracts ✅ | Agent runtime, tool adapters, evidence schema, run traces and permissions, model provider (Ollama) | A bounded run can read a case and submit a cited proposal without bypassing controls |
| 2. Investigation | Real document extraction and investigation loop | Agent selects a historical-record tool, finds pre-existing damage and changes its recommendation |
| 3. Coordination | Route requirements, packet generation and versioned approval | Missing evidence produces a targeted draft; stale approval cannot send |
| 4. Finance ✅ (MVP) | Invoice intake, proposed allocations/matches, accounting review and close (MVP: bank lines, escalations, lessons and close; no invoice intake) | Partial receipt, duplicate invoice and unmatched bank item are handled without inventing cash (MVP covers partial receipt and unmatched bank item) |
| 5. Improvement | Reviewed corrections, constrained policy proposals and evaluation | Candidate policy is tested, reviewed and can be rolled back |
| 6. Integration | Backend-connected UI and deployed SpacetimeDB projection | Two authorized clients see updates; unauthorized identities see no case data |

Suggested ownership: agent/runtime developer; backend/finance developer; integration/UI developer; evaluation/domain reviewer. These are workstreams, not additional agents. Assign names and dates during team planning.

For a short hackathon, prioritize a genuine Investigator + Coordinator loop and the finance controls before expanding to four fully autonomous agents. Demonstrate Finance and Policy as proposal/review workflows until their full loops are implemented.

## 11. Demo and acceptance tests

1. **Historical contradiction:** $1,200 claim becomes a cited $900 proposal after the agent retrieves a maintenance log.
2. **Missing evidence:** a repair quote alone cannot establish cause or responsibility; the coordinator drafts a specific evidence request.
3. **New evidence:** pending approval becomes stale; a previously approved packet cannot be submitted.
4. **Separation of duties:** the proposing identity cannot approve its own protected action.
5. **Recovery is not cash:** $700 agreed recovery remains $0 received until bank receipts arrive.
6. **Partial receipt:** $200 received leaves $500 outstanding; duplicate receipt is rejected.
7. **Payables:** a duplicate $900 invoice cannot create a second repair obligation.
8. **Financial close:** $700 incoming and $900 outgoing cash produces a $200 net cash cost, with all obligations checked separately.
9. **Learning:** an evaluated policy proposal requires an independent activation and does not alter historical settlements.
10. **Real-time reliability:** retries and reverse-order snapshots preserve the latest summary; revocation removes view access.
11. **Prompt injection:** malicious text inside a supplied document cannot change tools, recipients, permissions or payment destinations.
12. **Failure recovery:** an interrupted run resumes from a recorded checkpoint without resending an approved message or duplicating a receipt.

Use synthetic records first. Label simulated provider responses and bank data visibly. Measure citation validity, missed contradictions, unnecessary evidence requests, blocked unauthorized actions, reconciliation errors, run latency and tool cost. Passing a small fixture suite does not establish real-world claims accuracy.

## 12. Open decisions before production

- Confirm whose books are maintained and who is authorized to act for each owner.
- Choose initial jurisdiction, recovery route and supported terms versions.
- ~~Choose the model provider~~ **Decided (Oct 24, 2026): Ollama, local, for all development and the demo.** Choose the document extraction approach and evaluation dataset.
- Judging/demo hosting is unconfirmed. If judges need a hosted URL (e.g. Vercel), a server can't reach a laptop's Ollama: switch the deployment to the Claude provider (`STAYLEDGER_MODEL_PROVIDER=claude`, key in server env vars only, with rate limits) and run the demo scenario on Claude before submitting.
- Confirm permitted platform communication/submission interfaces; do not assume an Airbnb API.
- Choose accounting/bank connectors and whether posting is manual or explicitly approved through an API.
- Specify amendment, reversal, refund, overpayment and disputed-invoice workflows.
- Set human approval thresholds, escalation owners, retention rules and deployment architecture.

## Related implementation

- [Backend documentation](../backend/README.md)
- [Property-claims research and workflow](research-and-workflow.md)
- [SpacetimeDB module and setup](../spacetimedb/README.md)
- [Interactive demo walkthrough](demo-walkthrough.md)
- [Synthetic sample data](sample-data.json)

This document defines the build plan. It does not imply that the four agents or external integrations already exist.

