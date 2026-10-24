# Stayledger

Evidence-led damage claims and cost recovery for short-term-rental property managers. Stayledger investigates reported damage, prepares cited recovery requests (guest, Airbnb host-damage protection, or property insurance), and tracks what was actually recovered against what the repair cost.

All records and external outcomes are synthetic. No messages are sent and no funds move.

## Repository layout

| Path | What it is | Status |
| --- | --- | --- |
| [`backend/`](backend/README.md) | Python 3.12+ / SQLite source of truth: authenticated commands, evidence gates, approvals, receipts, policy versions | Tested, local only |
| `backend/stayledger/agents/` | Shared agent contracts and bounded run runtime | Contracts only; no LLM loop yet |
| `frontend/` | Interactive browser demo (independent of the backend for now) | Tested |
| [`spacetimedb/`](spacetimedb/README.md) | Real-time read model fed by the backend relay | Module tested; no live server |
| [`docs/`](docs/) | [Agent architecture plan](docs/agent-architecture-plan.md), [research](docs/research-and-workflow.md), [demo walkthrough](docs/demo-walkthrough.md), [sample data](docs/sample-data.json) | |

```text
Reviewer / agent ─▶ backend (authority: evidence, approvals, money) ─▶ SQLite
                                                   └─▶ sync queue ─▶ relay ─▶ SpacetimeDB ─▶ review clients (pending)
frontend demo (localStorage, not yet wired to backend)
```

## Run

```sh
cd frontend && npm start                 # demo at http://localhost:4173
cd backend && python -m stayledger.demo --db demo-01.sqlite   # end-to-end backend scenario
```

## Test

```sh
cd frontend && npm test
cd backend && python -m unittest discover -s tests -t .
cd spacetimedb && npm ci --ignore-scripts && npm run typecheck && npm test
```

`npm run build` in `frontend/` writes the single-file demo to `frontend/build/Stayledger.html` (not committed).

## Demo script

1. Review Pacific Loft: a historical inspection removes $300 of pre-existing damage from the $1,200 request.
2. Approve the corrected $900 draft; explicitly save the evidence policy.
3. Simulate an outcome: $200 guest agreement and $500 platform approval. Cash remains zero.
4. Open recovery finances and match both simulated receipts. $700 is received; $200 remains unrecovered against the $900 repair estimate.
5. Open Learning & policies and review Juniper House: the missing pre-arrival record escalates under the approved policy.
6. Inspect evidence records, export the audit, inject a scenario, or reset.

## Limits

The demo uses browser localStorage; roles there are illustrative, not authentication. No production ledger, real coverage decision, external integration or live model. Draft communications are never transmitted. Uploaded photos are not analyzed; evidence is seeded text records. Platform deadlines are intentionally not modeled as authoritative rules.

Contributors (people and coding agents): read [AGENTS.md](AGENTS.md) first.
