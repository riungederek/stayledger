# Stayledger hands-on test

Run `npm run build` in `frontend/` and open `frontend/build/Stayledger.html` (or `npm start` and open http://localhost:4173). Click Load sample data to add missing samples without erasing progress. For repeatable starting totals, click Reset demo and confirm; this clears local cases, policies and audit history only.

1. Select Pacific Loft (CL-1042). Expand each View source record. Initial request: $1,200.
2. Click Review evidence. The $300 table repair is pre-existing; the proposed request becomes $900.
3. Click Hold for investigation. Approve request draft must be disabled. Click Release hold.
4. Click Approve request draft, then Save evidence policy. Draft remains local; nothing is sent.
5. Click Simulate resolution. Guest $200 plus platform $500 equals $700 agreed recovery. Cash remains $0.
6. Click Open recovery ledger. Match the $200 guest receipt: received $200, outstanding $500. Match the $500 platform receipt: received $700, outstanding $0. Receipt buttons disable to prevent duplicates. $200 of the $900 repair remains unrecovered.
7. Open Learning & policies, then Review Juniper House. Missing condition evidence must produce Evidence needed and disable approval. This demo cannot resolve missing evidence through uploads; the richer backend has separate evidence commands.
8. Return to Claims desk and select Harbor Cottage (CL-1045). Review and approve its $460 window repair, then simulate resolution. Guest $160 plus platform $300 equals $460; match both in Recovery finances. Across both reconciled cases, total cash is $1,160 and outstanding recovery is $0.
9. Select Redwood Retreat (CL-1046), then Review evidence. Its $125 rug cleaning quote proves cost but does not establish responsibility. Approval stays disabled.
10. Click + New scenario. Cypress Studio (CL-1044), a $180 lamp claim, appears. Review it; the missing evidence blocks approval. Repeated injection does not duplicate the case.
11. Open Audit trail and Export audit JSON. Inspect case IDs, actors and reasons. Refresh the page: your progress should remain in this browser's local storage.

All names, properties, records and outcomes are synthetic. Source records are text, not uploaded photographs or original PDFs. The UI uses deterministic rules, local persistence and illustrative roles. It is not connected to the authenticated Python backend or SpacetimeDB. Browser checks exercise this interactive prototype; backend tests separately verify transaction, authorization, evidence and money controls.

For an untouched starting dataset, see sample-data.json. The interface loads built-in fixtures; it does not currently import arbitrary JSON.
