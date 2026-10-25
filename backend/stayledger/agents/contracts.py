"""Shared agent contracts. Agents propose; the service decides.

Every agent acts through a service role, so the service's role check, revision check,
idempotency and evidence gates apply to agent writes exactly as they do to humans.
`commands` narrows what an agent may propose further than its role allows.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    name: str
    role: str
    commands: frozenset
    max_steps: int = 8


@dataclass(frozen=True)
class Citation:
    source_id: str
    note: str = ''
    kind: str = 'evidence'  # evidence, bank_line, lesson or decision; each checked against its own table


@dataclass(frozen=True)
class Proposal:
    case_id: str
    expected_revision: int
    command: str
    payload: dict
    summary: str
    citations: tuple = ()


# One entry per agent in docs/agent-architecture-plan.md. Human-only commands
# (approve_request, record_settlement, activate_policy, ...) never appear here.
AGENTS = {
    'evidence_investigator': AgentSpec('evidence_investigator', 'evidence_agent', frozenset({'verify'})),
    'claims_coordinator': AgentSpec('claims_coordinator', 'claims_coordinator', frozenset({'draft_message'})),
    'finance_agent': AgentSpec('finance_agent', 'reconciliation_agent', frozenset({'record_receipt', 'escalate', 'propose_lesson'})),
    'policy_agent': AgentSpec('policy_agent', 'evidence_agent', frozenset({'propose_policy'})),
    # Returns a cited pricing recommendation for human review; recording it on a case needs a service command first.
    'pricing_reviewer': AgentSpec('pricing_reviewer', 'evidence_agent', frozenset()),
}
