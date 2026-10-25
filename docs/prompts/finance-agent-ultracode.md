ultracode

# Build the Stayledger Finance Agent: sandboxed, self-learning, explainable

You are building stage 4 (Finance) of [docs/agent-architecture-plan.md](../agent-architecture-plan.md) §5, extended with three product ideas from the team. Read AGENTS.md first: its invariants are non-negotiable. If any step below seems to require breaking one, **stop and ask**; don't work around it.

## The product, in one paragraph

A property manager (the Airbnb host/owner) sets a **sandbox**: hard limits on what the finance agent may do alone. Inside that sandbox the agent matches money coming in (and invoices going out) to cases. When something doesn't fit, it **escalates** to the manager. Each time the manager resolves an escalation, the agent **learns** a narrow, written-down **lesson**. Once the manager accepts that lesson, the agent handles similar situations alone, so escalations drop over time. When new data **contradicts** a lesson, the agent stops trusting that lesson and asks again. Every decision, whether made alone or escalated, can be opened by the manager as a plain-language story. The story traces back to the exact bank line, invoice, decision letter, photos, sandbox limit and lesson (with the past cases that taught it).

**Headline demo metric:** escalations per case fall across three similar cases (1, then 0, then 1 when a contradiction appears), and every step stays auditable.

## Decisions already made (build these as stated)

1. **The sandbox is the manager's and code enforces it.** It is versioned and its history is append-only. Only humans can set it, and setting it follows the same rule as policies: the proposer can't activate their own. A solo owner would need a second person; that is a known team question, so leave the rule in place and use two synthetic people in the demo. The checks run **inside `Service.command`** whenever the actor holds an agent role, not in the agent module, so a buggy or manipulated agent still can't exceed them. Learning never widens the sandbox.
2. **The agent learns, but the manager accepts each new lesson before the agent acts on it alone.** This follows the plan's §6 rule against self-activation; changing it needs team agreement. The agent proposes a lesson. Before it can be accepted, code replays it against past resolved escalations and fixture cases, the way `evaluate_policy` does: the lesson must agree with every past human resolution it would have matched. A human then accepts it with one command. The accepter must be a human and different from the proposer. The proposer is the agent, so the manager who resolved the case may accept it, which keeps a solo owner workable. From then on, matching cases are handled without asking. The result is one escalation per new pattern, not one per case.
3. **Contradiction narrows a lesson automatically.** A contradiction happens when a human resolves an escalation whose bank line matched a lesson's pattern, and the resolution differs from what the lesson says to do. The lesson's range then shrinks to the widest range its supporting cases cover. With no supporting cases left, it is suspended. Narrowing only reduces what the agent may do alone, so it is safe without a human. Widening or re-enabling a lesson needs a human.
4. **Bank line to case: code finds the candidates.** Code narrows the candidate cases by payer type, counterparty, outstanding allocation (within the lesson or sandbox tolerance) and date window. Exactly one candidate means proceed. Zero, or two or more, means escalate. A reference the model pulls from a memo may only break a tie between candidates that code already found. It never picks a case on its own (invariant 9).
5. **The demo is deterministic.** By default it runs on a recorded or fake provider, so escalation counts and stories are the same for every teammate. A `--live` flag uses Ollama.
6. **Code decides; the model interprets.** The model may extract structured fields from messy bank memos and invoice text, propose how to generalize a resolved case into a lesson, and nothing else. Code alone decides whether a lesson applies, whether the sandbox allows an action, and all arithmetic. Model output goes through `domain.cents()` and schema validation before it becomes a `Proposal`. Never act on raw model text.
7. **Explanations are built from stored structured data with a deterministic template.** No LLM-written explanations. Every amount and ID in the story must come from the stored decision trail.

## What exists today (verified Oct 24, 2026; re-check line numbers)

- `finance_agent = AgentSpec('finance_agent', 'reconciliation_agent', frozenset({'record_receipt'}))` at `backend/stayledger/agents/contracts.py:40`. It commits receipts directly, with no sandbox and no review.
- `record_receipt` at `service.py:242-253`:
  - checks currency and the payer's share
  - uses the `bank_id` primary key as a global duplicate guard
  - writes a two-line journal: debit `cash`, credit `recovery_clearing`
- `bank_id` is free text from the caller, and **no bank-transaction table exists**. An agent could invent cash, and an unmatched bank line has nowhere to live.
- `record_settlement` at `service.py:232-241` is human only (`finance_reviewer`). Allocations are limited to guest/platform/insurer, and the total can't exceed the approved amount.
- `totals()` at `domain.py:142-149` tracks incoming recovery only: no costs, invoices or net cost.
- `AgentRun.submit` at `runtime.py:17-34` accepts citations only if they are **case evidence IDs**, so bank lines, invoices and lessons can't be cited. The run trace is kept **in memory only** (`runtime.py:11`) and is lost after the run.
- Evidence (including photos and invoices) is a text description plus a hash. The `repair_invoice` kind exists but nothing reads it. There is no image reading, and you must not add any.
- `needs_reassessment` (`domain.py:106`) is never cleared. Don't fix this unless the demo path hits it; if it does, keep the fix minimal and tested.
- Each of these supersedes **every** draft in the outbox for the case (`service.py:177,186,200,206,304`): adding evidence (except `provider_decision`), a ruling, a route review, `verify`, and a policy activation. Don't put finance state in the outbox.
- Adding evidence to a settled case sets `needs_reassessment`, which blocks `record_receipt` permanently. A `repair_invoice` that arrives after settlement would freeze receipt matching on that case. Decision B below fixes this.
- The human-only guard in `tests/test_agents.py:27` checks only `approve_request`. Widen it to every human-only command, old and new.
- The existing policy lifecycle is at `service.py:259-305` (propose, evaluate, activate, rollback, with separation of duties). Reuse it for the sandbox if it fits cleanly; otherwise add a small parallel lifecycle with the same separation rule.

## Decided by the user (Oct 24, 2026)

- **A. Fee postings.** An accepted lesson counts as standing approval for the fee postings it covers, within the sandbox. This satisfies plan §5's "independent approval for … accounting postings": the human approval happens when the lesson is accepted, not per posting. Every fee posting's trail must cite the lesson and the person who accepted it. A posting outside the lesson's range or the sandbox still escalates.
- **B. Invoices that arrive after settlement.** `repair_invoice` evidence is exempt from invalidation, the same way `provider_decision` already is (`service.py:173-175`). It doesn't clear verification or approval, doesn't supersede drafts, and doesn't set `needs_reassessment`. This narrows invariant 5. Seungjun is getting team sign-off, so state it plainly in the PR description and update the invariant 5 wording in AGENTS.md to name the exemption. Add a test showing that a post-settlement invoice leaves receipt matching open, and that other evidence kinds still invalidate.

## Scope

### Must build (MVP)

**Data and commands.** All writes go through `Service.command`, each with a role, `expected_revision` where the case is touched, an idempotency key and tests.

| Capability | Who may call it | Notes |
| --- | --- | --- |
| Import bank lines | human or feed role, never the agent | Table keyed by unique external `bank_id`. Columns: date, signed amount in cents, currency, counterparty, memo. Memos are untrusted data. Each line is unmatched or matched; matching is derived, never edited by hand. |
| Match a receipt | agent, within the sandbox | `record_receipt` must reference an **imported** bank line, and its amount must equal that line exactly. No cash without a bank line. |
| Book a platform fee or shortfall | agent, within the sandbox | A modeled transition, not a silent write-off. It is bounded by the sandbox's maximum fee and needs an accepted lesson or a human resolution. Journal entry: fee expense against recovery clearing. Outstanding is reduced explicitly and the change is visible in totals. |
| Escalate | agent | Records the reason, the trail and what it would have done. |
| Resolve an escalation | human only | The resolution is structured (for example `classify_as: platform_fee`), not free text, so it can teach a lesson. |
| Propose a lesson | agent | Takes a structured pattern (payer, counterparty pattern, shortfall range in basis points, memo pattern, and so on), an action, and the IDs of the source escalations. |
| Evaluate / accept / narrow / re-enable a lesson | evaluate: anyone; accept and re-enable: human only, the accepter must differ from the proposer, and a passing evaluation of that exact lesson is required; narrow or suspend: automatic on contradiction | Lessons and their history are append-only. Track how often each lesson was applied and contradicted. |
| Record an invoice | agent or human | Duplicate check goes beyond filename: same normalized vendor and invoice number is a hard reject; same vendor, amount and close date is flagged for escalation. The invoice links to `repair_invoice` evidence. |
| Approve an invoice | human only | |
| Close summary | read only | Agreed, received, fees, invoice cost, unmatched lines and net cost. |

**Sandbox fields** (the minimum; the builder may rename them):
- an auto-match ceiling in cents
- a maximum fee in basis points
- which payers the agent may handle alone
- which actions always escalate (anything involving the insurer, anything outgoing)

**Decision trail.** Persist every agent decision, whether acted on or escalated, with:
- the input IDs: bank line, invoice, evidence (photos, decision letter)
- the ordered steps: each check, the value compared and the result
- each sandbox check: limit, value, pass or fail
- the lesson applied, if any, and the cases it came from
- the outcome, the run ID and the model name

Extend citation validation so bank lines, invoices and lessons are citable, each checked against its own table.

**Explain.** A read that returns the structured trail plus a template-rendered story for the owner. For example, for case B: "This $388 is Airbnb's payment for the sofa damage (bank line BL-…, decision letter EV-…, photos EV-…). It's $12 short (3%). On case A you told me a shortfall like this is Airbnb's fee, so I booked it as a fee (lesson L-1). It's under your $500 auto-match limit and your 5% fee limit, so I didn't ask you." Expose it through `server.py`.

**Agent module.** Put the logic in `backend/stayledger/agents/finance_agent.py`. It reads with `AgentRun.read_case` and new read helpers, and writes only through `AgentRun.submit(Proposal(...))`. Each run follows the same loop:
1. Load the unmatched bank lines for the case.
2. Have the model extract structured fields, or use a deterministic parser when the memo is clean.
3. Have code find the best accepted lesson and run the sandbox checks.
4. Act or escalate.
5. After a human resolution, propose a lesson.

Use `get_provider()` (Ollama `qwen3:14b` by default). Tests use the existing fake provider and make **no network calls**.

**Demo** (`backend/stayledger/finance_demo.py`, or an extension of `demo.py`; synthetic data only). It prints the escalation count and the explain story at each step:
1. **Case A** settles with guest $200 and platform $500.
   - The guest pays exactly $200: auto-matched, no escalation.
   - The platform pays $485 with memo "AIRBNB PAYOUT …", 3% short, and no lesson exists yet: **escalate**.
   - The manager resolves it as a platform fee. The agent proposes lesson L-1. The agent generalizes that Airbnb shortfalls vary, so L-1 covers payer platform, counterparty "AIRBNB" and a 0–15% shortfall. The lesson passes evaluation and the manager accepts it.
2. **Case B** settles with platform $400. Airbnb pays $388 (3% short). The lesson applies and it is within the sandbox: **0 escalations**, and the story cites lesson L-1 and case A.
3. **Case C** settles with platform $400. Airbnb pays $352 (12% short). L-1's pattern matches, but 12% is over the sandbox's 5% fee limit, so the agent **escalates**. The manager resolves it as "partial payment, more coming", which contradicts L-1. L-1 is **narrowed** to 0–3%, the range its supporting cases cover, and stays active. The story shows the change. A later $48 Airbnb line then matches the remaining case C allocation exactly.
4. A bank line from an unknown counterparty stays **unmatched**: no cash is invented, and it shows in the close summary.
5. Case A has a $900 vendor invoice. A duplicate of it is rejected, and a near-duplicate is escalated.
6. A payment that matches L-1 but is over the $500 auto-match ceiling escalates **even though the lesson matches**.
7. The close summary for case A shows agreed $700, received $685, fees $15, invoice cost $900 and net cost $215 (900 − 685). Don't subtract the fee a second time.

### Stretch (only after the MVP is green and reviewed)

- A panel in the frontend demo (`frontend/src`, plain ES modules, logic in `engine.mjs`) showing the escalation count and a clickable decision trail. The frontend isn't connected to the backend, so it can use a JSON export of the demo run.
- Matching outgoing vendor payments to approved invoices. The agent may match them, but there is no transfer execution ever.

### Out of scope

- reading images
- real bank, Airbnb or insurer connectors
- refunds and chargebacks beyond the fee/shortfall transition
- owner disbursements, tax, multiple legal entities
- changing any invariant in AGENTS.md
- adding dependencies

## How to run this (phases; run a workflow per phase and read each result before the next)

1. **Understand.** Use parallel readers to confirm every fact under "What exists today", with current file:line. Report any drift.
2. **Design.** Write `docs/superpowers/specs/2026-10-24-finance-agent-design.md` covering:
   - tables and commands, with roles and validations
   - where the sandbox checks sit
   - the lesson data model and its matching rule
   - the contradiction rule
   - the decision-trail schema
   - the explain template
   - the test list

   Run 2–3 independent design attempts (minimal diff, safety first, demo first), judge them against the invariants and this brief, then combine. Keep `service.py`, `domain.py` and `contracts.py` diffs small. Put pure finance rules (lesson matching, sandbox checks, story rendering) in a new `backend/stayledger/finance.py` with no SQLite and no I/O, and keep agent logic in `agents/finance_agent.py`. **Stop and show the user the spec before implementing.**
3. **Implement**, test first. Python 3.12 standard library only, compact style matching the repo, `require(cond, msg)` for domain errors. Money is integer USD cents everywhere.
4. **Review adversarially.** Assign separate verifiers to try to break each of these, and fix what survives:
   - Can the agent create cash without an imported bank line?
   - Can it exceed a sandbox limit through any command or ordering?
   - Can it accept or re-enable its own lesson, or widen the sandbox?
   - Does a contradiction reliably suspend or narrow a lesson?
   - Can a bank memo or invoice text steer a tool, recipient or amount (prompt injection; invariant 9)?
   - Does every number and ID in an explain story exist in the stored trail?
   - Does the idempotency replay or `expected_revision` break under retries?
   - Are all human-only commands guarded in `test_agents.py`?
5. **Verify and hand off.**
   - Run `cd backend && python -m unittest discover -s tests -t .` (and the frontend tests if you touched the frontend).
   - Run the demo and paste its output.
   - Update the AGENTS.md "Status" section and the "Built today" line in plan §5.
   - Commit on branch `seungjun` with imperative messages that explain why. Don't push or open a PR without asking.

## Done means

- Every demo step above runs and prints the expected escalation counts and stories.
- Stage 4's completion criterion holds: a partial receipt, a duplicate invoice and an unmatched bank item are handled without inventing cash.
- All tests pass with no network.
- The adversarial review finds nothing open.
- The spec and the status docs match the code.
