"""Celery-taken van core: de planningstaak (PLAN_CELERY_BEAT COMMIT_3).

Beat stuurt per geplande regel alleen de naam uit ``core/planning.py``; de taak draait dan dat
command. Dun: de logica (slot, contextscheiding, melden) staat in ``core.services.planning``.
"""

from __future__ import annotations

from typing import Any

from billiard.exceptions import WorkerLostError
from celery import Task, shared_task
from celery.exceptions import TimeLimitExceeded
from celery.signals import task_failure

from core import planning
from core.logging import get_logger
from core.services.planning import meld_afgebroken, ruim_slot_op, voer_planningstaak_uit

logger = get_logger(__name__)


# Geen reject_on_worker_lost: een gedode taak gaat niet terug de queue in (dan zou een taak die
# steeds het geheugen vol laat lopen eindeloos herstarten, en een geldtaak dubbel kunnen lopen).
# Wel altijd een melding, zie meld_gedode_planningstaak; de volgende geplande run vangt het op.
@shared_task(  # type: ignore[untyped-decorator]
    bind=True, name="core.tasks.planningstaak", ignore_result=True, acks_late=True
)
def planningstaak(self: Task, naam: str) -> str:
    """Draai één taak uit de takenlijst; een opnieuw afgeleverd bericht telt als herhaling."""
    herhaald = bool((self.request.delivery_info or {}).get("redelivered"))
    return voer_planningstaak_uit(naam, herhaald=herhaald)


def meld_gedode_planningstaak(exception: BaseException | None, args: Any) -> bool:
    """Meld een planningstaak die het workerkind niet overleefde; ``True`` als er gemeld is.

    Een gewone fout meldt de taak zelf (in het kind). Een gedood kind (geheugen vol, kill) of
    een harde tijdslimiet ziet alleen het hoofdproces; dat komt hier langs.
    """
    if isinstance(exception, WorkerLostError):
        reden = "workerkind gestopt (meestal geheugen vol)"
    elif isinstance(exception, TimeLimitExceeded):
        reden = "harde tijdslimiet"
    else:
        return False
    naam = args[0] if args else ""
    try:
        taak = planning.taak(str(naam))
        argv = [taak.command, *taak.args]
    except KeyError:
        taak = None
        argv = [str(naam) or "onbekende planningstaak"]
    if taak is not None:
        # Het kind gaf zijn slot niet meer vrij; anders slaat de volgende run tot de TTL over.
        ruim_slot_op(taak.slot)
    logger.error("CRON_AFGEBROKEN", taak=" ".join(argv), reden=reden)
    meld_afgebroken(argv, reden)
    return True


@task_failure.connect(sender=planningstaak)  # type: ignore[untyped-decorator]
def _bij_mislukte_planningstaak(
    sender: Any = None, exception: BaseException | None = None, args: Any = None, **_: Any
) -> None:
    meld_gedode_planningstaak(exception, args)
