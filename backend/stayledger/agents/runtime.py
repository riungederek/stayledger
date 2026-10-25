"""Bounded agent run: read the case, submit cited proposals through the service, record a trace."""
import uuid
from ..domain import DomainError, require


class AgentRun:
    def __init__(self, service, spec, run_id=None):
        self.service, self.spec = service, spec
        self.run_id = run_id or uuid.uuid4().hex
        # ponytail: in-memory trace; persist to an agent_runs table when runs must resume after a crash.
        self.trace = []

    def read_case(self, case_id):
        self._step('read_case', case_id)
        return self.service.get(case_id)

    def read(self, name, *args):
        self._step('read', '', name=name, args=list(args))
        return self.service.read(name, *args)

    def submit(self, proposal):
        step = self._step('submit', proposal.case_id, command=proposal.command, summary=proposal.summary,
                          citations=[c.source_id for c in proposal.citations])
        try:
            require(proposal.command in self.spec.commands, f'{self.spec.name} may not propose {proposal.command}')
            require(proposal.summary.strip(), 'Proposal needs a summary')
            if proposal.citations:
                unknown = self.service.read('citable', proposal.case_id or proposal.payload.get('case_id', ''),
                                            [(c.kind, c.source_id) for c in proposal.citations])
                require(not unknown, f'Citations not in case evidence or finance records: {unknown}')
            # Deterministic key: replaying the same run step returns the stored response instead of writing twice.
            result = self.service.command(self.spec.name, self.spec.role, proposal.command, proposal.case_id,
                                          proposal.payload, f'{self.run_id}:{step["step"]}', proposal.expected_revision)
        except DomainError as exc:
            step.update(status='rejected', reason=str(exc))
            raise
        step['status'] = 'accepted'
        return result

    def _step(self, tool, case_id, **details):
        require(len(self.trace) < self.spec.max_steps, 'Step budget exhausted; escalate to a human')
        step = {'run_id': self.run_id, 'agent': self.spec.name, 'step': len(self.trace) + 1,
                'tool': tool, 'case_id': case_id, 'status': 'ok', **details}
        self.trace.append(step)
        return step
