"""Persisted authority for a live IM listener, independent of the starting request."""
from dataclasses import dataclass, field

from deeptutor.multi_user.execution import Execution
from deeptutor.multi_user.campus import job_identity


@dataclass(frozen=True)
class PartnerExecution(Execution):
    manager: object = field(default=None, repr=False)

    def check(self):
        actor = self.actor
        config = self.manager.load_config(self.partner_id)
        if (not actor.generation or not config or config.owner_id != actor.id
                or config.owner_generation != actor.generation or job_identity(actor.id) != actor):
            raise PermissionError("Partner authorization expired")
        return actor
