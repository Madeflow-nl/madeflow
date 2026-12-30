"""Signals van recurring_orders: eenmalige extra's volgen hun orderregel.

Zie `recurring_orders.services.extra_regel_bewaking`. `post_init` onthoudt het
aantal zonder query; alleen een echte verlaging of verwijdering kost een query.
"""

from __future__ import annotations

from typing import Any

from django.db.models.signals import post_init, post_save, pre_delete
from django.dispatch import receiver

from orders.models import OrderLine
from recurring_orders.services.extra_regel_bewaking import regel_verlaagd, regel_verwijderd

_AANTAL = "_aantal_bij_laden"


@receiver(post_init, sender=OrderLine)
def _onthoud_aantal(sender: type[OrderLine], instance: OrderLine, **kwargs: Any) -> None:
    # Via __dict__: een uitgesteld veld (`.only()`) mag hier geen query kosten.
    setattr(instance, _AANTAL, instance.__dict__.get("quantity"))


@receiver(post_save, sender=OrderLine)
def _volg_verlaging(
    sender: type[OrderLine], instance: OrderLine, created: bool, **kwargs: Any
) -> None:
    oud = getattr(instance, _AANTAL, None)
    nieuw = instance.__dict__.get("quantity")
    setattr(instance, _AANTAL, nieuw)
    if created or oud is None or nieuw is None:
        return
    regel_verlaagd(instance.pk, int(oud), int(nieuw))


@receiver(pre_delete, sender=OrderLine)
def _volg_verwijdering(sender: type[OrderLine], instance: OrderLine, **kwargs: Any) -> None:
    regel_verwijderd(instance.pk)
