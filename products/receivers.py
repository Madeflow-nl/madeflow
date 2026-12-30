"""Fail-closed vangnet voor de receptkoppeling (docs/features/winkelpaginas.md, "Recepten").

Elk schrijfpad (service, API, admin, shell) dat producten aan een recept hangt, loopt via
``m2m_changed``. Een product van een andere tenant, of een recept dat aan zichzelf hangt,
wordt hier geweigerd voordat er iets in de database komt.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from products.models import Product


@receiver(m2m_changed, sender=Product.producten_in_recept.through)
def grendel_receptkoppeling(
    sender: Any, instance: Any, action: str, reverse: bool, pk_set: set[int] | None, **kwargs: Any
) -> None:
    if action != "pre_add" or not pk_set:
        return
    if reverse:
        # instance is het product; pk_set zijn recepten.
        vreemd = (
            Product.objects.filter(pk__in=pk_set).exclude(tenant_id=instance.tenant_id).exists()
        )
    else:
        if instance.pk in pk_set:
            raise ValidationError("Een recept kan niet in zichzelf zitten.")
        vreemd = (
            Product.objects.filter(pk__in=pk_set).exclude(tenant_id=instance.tenant_id).exists()
        )
    if vreemd:
        raise ValidationError("Recept en product moeten bij dezelfde bakkerij horen.")
