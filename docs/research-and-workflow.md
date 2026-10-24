# Property-claim verification: research and implemented workflow

Researched October 24, 2026. This design borrows verification practices from US property claims. It does not treat every short-term rental as covered by a homeowners policy, or Airbnb host damage protection as ordinary insurance.

## Findings that changed the backend

**Document loss and value separately.** NAIC advises notifying the insurer, identifying damaged property, recording photos/video and retaining receipts. It also acknowledges reconstruction from alternative records when originals are lost. Accordingly, our workflow records incident evidence and valuation evidence separately. An estimate proves a proposed cost, not when damage occurred or who caused it. Missing a particular photograph creates a review question, not an automatic denial. [NAIC: filing a homeowners claim](https://content.naic.org/article/what-you-need-know-when-filing-homeowners-claim)

**Mitigation and adjuster review matter.** Amica describes safety/temporary protection, wide and close-up images, inventory and purchase records, repair documentation, and an adjuster's assessment. We added a mitigation-assessment gate and support for inspections, inventories, estimates and expert reports. Evidence is linked by item. An agent may propose a finding; source contradictions and human rulings remain visible. Our stored text hashes are integrity controls, not proof of authenticity. [Amica: documenting home damage](https://www.amica.com/resources/home/guide-to-documenting-home-damage)

**Verify the actual insurance route.** NAIC cautions that standard homeowners/dwelling coverage may not address short-term-rental exposures. The insurance branch now requires a human review of the attached policy's property, effective dates, rental-use provisions, valuation basis, deductible and limit. We never infer coverage merely from the existence of a policy. [NAIC: home-sharing insurance](https://content.naic.org/article/consumer-insight-renting-out-your-home-you-need-insurance-coverage-home-sharing-rentals)

**Settlement and payment can occur in stages.** California's residential-claims guide discusses adjuster assessment and actual-cash-value versus replacement-cost treatment. A separate illustrative valuation function shows how stated depreciation, deductible, limits and conditional later recovery can affect a hypothetical policy. This function is not a coverage decision or a universal legal formula. Approved recovery, receipts and outstanding amounts remain separate. [California Department of Insurance: Residential Property Claims Guide](https://www.insurance.ca.gov/01-consumers/105-type/95-guides/03-res/upload/IG-Residential-Property-Claims-Guide-Updated-022725.pdf)

**Airbnb is a distinct route.** Airbnb describes guest-first reimbursement requests and platform review; it states that host damage protection is not insurance, subject to jurisdiction-specific details. We preserve separate `host_damage_protection` and `property_insurance` routes. A recorded platform outcome must cite a provider decision; no real filing or payment is made. [Airbnb: host damage protection](https://www.airbnb.com/help/article/279)

## Workflow

1. **Intake:** identify property, reported loss date, claim items, route, currency and authority.
2. **Preserve evidence:** record source, observed/received times, item relationship and content hash; record safety/mitigation assessment.
3. **Verify facts:** distinguish observations, source assertions, repair estimates and disagreements. A human may rule on an item with citations; that ruling is tied to the evidence revision.
4. **Review route:** for insurance, attach the actual policy and have an authorized person record routing context. Coverage remains undetermined by this tool.
5. **Assess value:** collect itemized repair scope and valuation support. Policy-specific arithmetic requires explicit assumptions; do not equate replacement retail price with entitlement.
6. **Prepare packet:** run hard controls; escalate missing evidence via an unsent request draft. A different human approves a ready request. Store the packet and communication draft locally.
7. **Record outside outcome:** a finance reviewer records sourced payer allocations. The system cannot adjudicate liability, insurance coverage or AirCover eligibility.
8. **Reconcile:** match bank transaction IDs to payer allocations; protect against duplicate/overlapping recovery; keep expected money separate from received cash.
9. **Supplement/reassess:** new evidence supersedes a pending packet. Evidence arriving after settlement preserves history and blocks further automation pending provider reassessment. Full amendments/reversals are not implemented.
10. **Improve:** propose an operating-policy revision, replay fixtures and current cases, obtain independent approval, and record the policy version used.

## Deliberate boundaries

- The system has structured evidence records, not OCR, photo forensics, or AI fraud detection. It does not infer intent from an inconsistency.
- A human-reviewed provider decision is required for settlement; source authenticity is a real operational dependency, not something a hash solves.
- Claims deadlines depend on route, jurisdiction, terms and the triggering event. Airbnb help materials and detailed terms can describe different procedural stages. We do not collapse those into a universal deadline or claim to have built a filing scheduler.
- Homeowners claims often concern covered causes of loss rather than proof that a guest was responsible. The cause-review gate permits expert/inspection evidence or a reasoned human ruling; it is not a guest-liability rule for all insurance claims.
- Depreciation, exclusions, limits, repair conditions, other recoveries and subrogation need route-specific treatment before real operations. The prototype enforces an aggregate recovery ceiling but does not implement insurer coordination or subrogation.
- Communications and claim packets remain unsent. Any future delivery connector needs explicit authorization and delivery-state tracking.
