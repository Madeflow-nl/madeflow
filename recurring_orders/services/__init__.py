"""Services voor recurring_orders.

Eigenaar van alle schrijf-operaties op `OrderSchedule`. Sinds COMMIT_6 gesplitst
over submodules:

- `services/create.py`: create/update/pause/resume/stop + business-rule helpers
  + dual-write naar `ScheduleTemplate` achter feature-flag.
- `services/generate.py`: `generate_due_order` (cron-pad) + line-input helpers.
- `services/template_edit.py`: placeholder voor fase 4 (klant-edit van template).
- `services/audit.py`: placeholder voor COMMIT_11 (audit-log hooks).

Re-exports houden externe `from recurring_orders.services import X` werkend.
"""

from __future__ import annotations

from recurring_orders.services.create import (
    ScheduleValidationError,
    create_schedule,
    pause_schedule,
    resume_schedule,
    stop_schedule,
    update_schedule,
)
from recurring_orders.services.generate import (
    _build_idempotency_key,
    _build_line_inputs,
    _extract_option_ids,
    generate_due_order,
)

__all__ = [
    "ScheduleValidationError",
    "_build_idempotency_key",
    "_build_line_inputs",
    "_extract_option_ids",
    "create_schedule",
    "generate_due_order",
    "pause_schedule",
    "resume_schedule",
    "stop_schedule",
    "update_schedule",
]
