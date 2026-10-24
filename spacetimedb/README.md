# Stayledger + SpacetimeDB

SpacetimeDB is the real-time read model. The Python/SQLite backend remains the authority for evidence, approvals and money. This avoids attempting a distributed financial transaction across two databases.

```text
Agent or reviewer command
  -> authenticated Python service
  -> ONE SQLite transaction: event + case projection + journal + sync_queue
  -> durable relay, retrying failures
  -> SpacetimeDB publish_snapshot reducer
  -> private case_snapshot table
  -> caller-scoped my_cases view
  -> subscribed review clients (client integration pending)
```

A failed network call leaves the committed claim safe and its update queued. A crashed relay's lease expires after 60 seconds. Delivery is at least once: identical retries are harmless, earlier revisions are ignored, and conflicting content for the same revision is rejected. Only summaries are copied; evidence documents, property addresses and communication drafts stay out of this read model. Summaries still require authenticated access.

## Module and authorization

`src/index.ts` uses SpacetimeDB 2.12.0. Private membership and snapshot tables are never directly subscribable. The public `my_cases` view returns rows only for an allowed viewer's organization. The publishing identity can write but cannot read this view. The initialization caller becomes the demo administrator for `northstar`; that identity grants publisher/viewer identities using `grant_access`. An administrator may revoke them. This is a single-organization demo bootstrap, not a production tenant-provisioning system.

The explicit reducer name `publish_snapshot` matches the relay HTTP path. It takes positional arguments `[organization, caseId, revision, body]`. Financial summary values must be nonnegative safe integers and received plus outstanding must equal agreed recovery.

## Verified locally

From this directory, with Node 22+ and npm available:

```powershell
npm ci --ignore-scripts
npm run typecheck
npm test
```

Tests use the official SpacetimeDB module test harness and its datastore runtime. They cover authorization, revocation, conflicting revisions, delayed deliveries, financial consistency, and the 30 actual snapshots from the synthetic Python demo delivered in reverse order. `src/demo-snapshots.json` is a synthetic interoperability fixture, not customer data.

No standalone SpacetimeDB server was installed or started, and HTTP publication and live subscription delivery have not been tested end to end. The earlier HTML frontend is not wired to this backend.

## Deployment handoff

1. Install a compatible SpacetimeDB CLI/server and publish this TypeScript module to a local or chosen private database. Follow the official publishing instructions for that server version.
2. Using the initializing administrator, call `grant_access` with the relay identity and role `publisher`; grant client identities `viewer`. The token must resolve to the exact granted identity. Do not use anonymous public claim tables.
3. Set environment variables in the relay process, without committing credentials:

```powershell
$env:SPACETIME_URL = 'http://127.0.0.1:3000'
$env:SPACETIME_DATABASE = 'stayledger'
# Set SPACETIME_PUBLISHER_TOKEN securely to the authorized identity token.
cd ../backend
python -m stayledger.spacetime_relay --db PATH_TO_BACKEND_DATABASE --limit 100
```

The relay performs one bounded drain. A process supervisor must rerun it to deliver new updates and retry backoff. Configure HTTPS for any non-loopback endpoint. Redirects are rejected to avoid forwarding credentials. The source database is currently single-organization and the relay defaults to `northstar`; do not repoint it at another tenant without an explicit provisioning/migration design.

4. Generate client bindings for the deployed module, authenticate each client, and subscribe to `SELECT * FROM my_cases`. Display revision and receipt time so users can recognize a stale read model. Send financial commands to the authenticated Python API, never through client-side balance edits.

Existing databases created before the sync queue feature do not automatically backfill old case states. Use a fresh demo database, or implement an audited snapshot backfill before migrating existing data. Monitor pending rows, failed attempts and oldest undelivered update; archive delivered rows under a retention policy. The API audit endpoint reports queue counts.

## References

- [Official module tests](https://spacetimedb.com/docs/how-to/unit-testing/)
- [Caller-scoped views](https://spacetimedb.com/docs/functions/views/)
- [Reducer HTTP calls](https://spacetimedb.com/docs/http/database/)
- [Building and publishing](https://spacetimedb.com/docs/databases/building-publishing/)
