"""Models voor recurring_orders.

Gesplitst over submodules:
- `schedule.py`: OrderSchedule + ScheduleOrderLink (bestaande domein, sinds 2026-01).
- `template.py`: ScheduleTemplate + ScheduleTemplateLine (dedicated template-domein,
  vervangt op termijn de `OrderSchedule.template_order`-FK. Zie COMMIT_4 t/m 8
  in PLAN_ORDER_WIJZIGING.md).
- `extra.py`: ScheduleExtraLine (eenmalig iets extra's bij de eerstvolgende run,
  zie PLAN_EENMALIG_TOEVOEGEN.md).
- `exception.py`: ScheduleRunException (op één datum anders of overgeslagen,
  zie PLAN_HERHAALBESTELLING_BEGRIJPELIJK.md fase B).

Re-exports zorgen dat externe `from recurring_orders.models import X` blijft werken.
"""

from __future__ import annotations

from recurring_orders.models.checkout_intent import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_CHOICES,
    INTENT_STATUS_EXPIRED,
    INTENT_STATUS_PENDING,
    INTENT_STATUS_REJECTED,
    RecurringCheckoutIntent,
)
from recurring_orders.models.exception import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    ScheduleRunException,
)
from recurring_orders.models.extra import (
    EXTRA_LINE_MAX_QUANTITY,
    EXTRA_LINE_MIN_QUANTITY,
    ScheduleExtraLine,
)
from recurring_orders.models.schedule import (
    FREQUENCY_BIWEEKLY,
    FREQUENCY_CHOICES,
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_MONTHLY,
    FREQUENCY_SPECIFIC_WEEKDAYS,
    FREQUENCY_WEEKLY,
    OrderSchedule,
    ScheduleOrderLink,
)
from recurring_orders.models.template import ScheduleTemplate, ScheduleTemplateLine

__all__ = [
    "EXTRA_LINE_MAX_QUANTITY",
    "EXTRA_LINE_MIN_QUANTITY",
    "FREQUENCY_BIWEEKLY",
    "FREQUENCY_CHOICES",
    "FREQUENCY_CUSTOM_INTERVAL",
    "FREQUENCY_MONTHLY",
    "FREQUENCY_SPECIFIC_WEEKDAYS",
    "FREQUENCY_WEEKLY",
    "INTENT_STATUS_ACTIVATED",
    "INTENT_STATUS_AWAITING_ACTIVATION",
    "INTENT_STATUS_CHOICES",
    "INTENT_STATUS_EXPIRED",
    "INTENT_STATUS_PENDING",
    "INTENT_STATUS_REJECTED",
    "OrderSchedule",
    "RecurringCheckoutIntent",
    "SOORT_AFWIJKEND",
    "SOORT_OVERSLAAN",
    "ScheduleExtraLine",
    "ScheduleOrderLink",
    "ScheduleRunException",
    "ScheduleTemplate",
    "ScheduleTemplateLine",
]
