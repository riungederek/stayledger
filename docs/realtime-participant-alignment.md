# Shared case synchronization across participants and agents

## Goal

One authoritative case timeline, delivered in real time through SpacetimeDB. Every agent and participant works from the same recorded facts, with access limited by role and case membership.

The local live monitor currently demonstrates backend event -> durable queue -> SpacetimeDB -> authenticated subscription. The full host, guest and platform portal experience is proposed below; it has not been implemented.

## Data and permissions

| View | May see | May propose or submit |
| --- | --- | --- |
| Host/property manager | Own properties, case progress, shared evidence, approved outcomes and permitted recovery totals | Reports, evidence, corrections; approvals only where explicitly authorized |
| Guest | Their case, the request, relevant evidence explicitly shared with them, their messages and own agreed contribution | Response, dispute and supporting evidence; never a direct balance change |
| Investigator | Assigned case evidence and relevant history | Cited findings and evidence requests |
| Coordinator | Approved findings, route requirements and permitted communication history | Draft packets/messages, submission approval requests |
| Finance agent | Authorized settlement records, imported bank lines, finance decisions and accounting context | Validated matches, escalations and proposed lessons under existing limits |
| Policy agent | Reviewed outcomes, corrections and scoped evaluation examples | Policy proposal; separate human activation |
| Platform record | Approved submission packet, external reference, imported response and status | An authenticated connector may import provider events; a reviewer may manually import a sourced response |

The current organization-wide my_cases view is insufficient for these roles. Add case membership and explicit audience rules before connecting guest clients. Do not grant guests the existing viewer role and assume isolation is handled.

## Authoritative workflow

1. A participant or agent submits an authenticated backend command with expected revision and idempotency key.
2. Service.command validates identity, case membership, role, approval gates and state. Agent clients never supply trusted role claims themselves.
3. One SQLite transaction commits the event, updated case projection and durable sync-queue entry.
4. The relay publishes an audience-safe projection with its revision to SpacetimeDB.
5. Scoped subscription views select allowed cases AND allowed fields. Prefer separate shared, guest and internal/finance projections over one body containing private fields.
6. Clients receive the new revision, update the visible state and show the latest sync time. A pending or disconnected state must be visible.
7. A later action based on an old revision is rejected and re-read. Delivery is at least once; idempotency prevents duplicated business actions and monotonic revisions prevent regression.

Presence, typing indicators and live cursors can be ephemeral. Evidence, statements, approvals, obligations and cash must be durable backend events. Agent drafts are not participant-visible messages until a human approves the exact content and audience.

## Agent coordination

Use a small deterministic coordinator to schedule work from case events. Persist run IDs, input revision, cited sources, policy version, tool results and concise status summaries. Do not put private model reasoning in the shared timeline.

- New material evidence invalidates dependent findings and pending approvals and schedules investigation.
- Approved findings can schedule packet preparation.
- An imported provider outcome schedules finance review; approval alone does not count as received cash.
- A matched bank receipt updates permitted financial views.
- A reviewed correction may schedule lesson evaluation.

Persist job leases and stable idempotency keys so two workers cannot apply an action twice. Use expected revisions for concurrency; do not hold a SQL transaction across a model or network call. A failed subscriber must not halt claims processing.

## Airbnb and insurer boundary

SpacetimeDB synchronizes our application; it does not grant access to Airbnb, AirCover or insurer systems. Do not show an Airbnb-connected badge unless an authorized connector is actually configured and verified.

Start with manual sourced imports: provider reference, source document, external event timestamp, recorded timestamp and importer identity. Mark these as manually recorded, not live provider events.

For an authorized integration later, validate webhook authenticity, deduplicate external event IDs, map to a case using trusted references, persist the raw response securely, normalize it through backend commands, and publish only approved audience fields. Track submission versus acknowledgement versus provider decision separately. Outgoing submissions use an approved outbox and record receipt/acknowledgement; a successful local draft is not proof of delivery.

## SpacetimeDB changes proposed

- Keep member identities; add case-level grants and role/audience membership.
- Use private projections for shared case facts, host finance, guest requests and internal agent progress.
- Expose caller-scoped views that filter both cases and fields. Source attachments require short-lived backend access checks, not public URLs in snapshot bodies.
- Include revision, source recorded time and projection receipt time.
- Define a source-consistent projection bundle or revision watermark so a client does not present fields from incompatible revisions as one final decision.
- Record provider timestamps separately; arrival order is not event order.
- Reconnect and re-subscribe with a fresh snapshot; expose lag when the relay is behind.
- Add audited backfill for pre-existing cases and durable relay supervision.

## Verification before launch

Use synthetic two-case/two-organization fixtures. Verify guest A cannot read guest B's case; guests cannot see owner accounts, bank references or internal notes; removed grants disappear from active subscriptions; restricted fields do not leak in subscription payloads or logs; reconnect receives the current state; stale agent proposals are blocked; duplicate and reordered provider events do not duplicate receipts or regress status; changes to evidence supersede approvals; external outages leave the backend usable; and host/guest displays agree on the same shared request revision.

## Build order

1. Agree shared event schema and audience rules with the team.
2. Add backend case-membership authorization and audience-safe outbox projections.
3. Extend private SpacetimeDB tables/views with access-control tests.
4. Wire internal agent progress and host view first; add the guest view only after negative authorization tests pass.
5. Implement manual provider response import, clearly labeled in the timeline.
6. Add authorized provider connectors when access is available.

The landing page's role switcher illustrates this intended experience. It is a preview, not an authenticated participant portal.
