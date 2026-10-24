# Stayledger

## Database backend (new)

The local Python/SQLite backend is in [backend/README.md](backend/README.md). It provides authenticated commands, evidence verification, event replay, approval invalidation, receipt journals, and tested policy versions. Research and workflow decisions are in [backend/research-and-workflow.md](backend/research-and-workflow.md). The HTML demo below remains independent and is not wired to the backend yet.

An interactive, deterministic damage-claims and recovery prototype for a fictional property manager. All records and external outcomes are simulated. No messages are sent and no funds move.

## Run

Serve `dist` with any static HTTP server (for example `python -m http.server 4173 --directory dist`). Open http://localhost:4173. Run checks with `node test.mjs`.

## Demo

1. Review Pacific Loft: a historical inspection removes $300 of pre-existing damage from the $1,200 request.
2. Approve the corrected $900 draft; explicitly save the evidence policy.
3. Simulate an outcome: $200 guest agreement and $500 platform approval. Cash remains zero.
4. Open recovery finances and match both simulated receipts. $700 is received; $200 remains unrecovered against the $900 repair estimate.
5. Open Learning & policies and review Juniper House: the missing pre-arrival record escalates under the approved policy.
6. Inspect evidence records, export the audit, inject a scenario, or reset.

## Limits

Browser localStorage only; not a multi-user system. Roles are illustrative, not authentication. No production ledger, immutable audit storage, real coverage decision, integration, or live model. Draft communications are never transmitted. No uploaded photos are analyzed; source evidence consists of seeded text records. Platform deadlines are intentionally not modeled as authoritative rules.

## Real-time module

[SpacetimeDB setup](spacetimedb/README.md) documents the authorized read model and durable delivery queue. The module is tested locally; a standalone server and live client subscriptions have not been connected.

## Test and rebuild

```sh
node test.mjs
node bundle.mjs
node test-bundle.mjs
python -m unittest discover -s backend -p "test_*.py"
cd spacetimedb
npm ci --ignore-scripts
npm run typecheck
npm test
```

Open `Stayledger.html` for the standalone demo. See [the hands-on test walkthrough](TEST-WALKTHROUGH.md) and [synthetic sample data](sample-data.json).
