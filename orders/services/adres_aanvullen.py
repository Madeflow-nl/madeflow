"""Verzendadres van een post-bestelling aanvullen (docs/features/verzendkoppeling.md).

Waarheids-contract: de losse delen (voor het label) en ``shipping_address_1`` (voor pakbon
en factuur) worden samen gezet, zodat ze nooit twee adressen tonen. Alleen zolang er nog
geen bruikbaar label is: na een label of een scan zou een nieuw adres niet meer op het
pakket staan.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from core.services.activity_log import log_activity

_VELDEN = (
    "shipping_street",
    "shipping_house_number",
    "shipping_house_number_suffix",
    "shipping_postcode",
    "shipping_city",
    "shipping_address_1",
)


class AdresGeweigerd(ValueError):
    """Dit adres kan nu niet aangepast worden; de reden is voor de bakker."""


def adres_weigerreden(tenant: Any, order: Any) -> str | None:
    """Waarom het adres nu niet aangepast kan worden, of ``None``. Fail-closed."""
    from integrations.models import Zending
    from integrations.vervoerders.base import FOUT

    nummer = order.order_number or order.pk
    if order.tenant_id != tenant.pk:
        return gettext("Deze bestelling hoort niet bij jouw bakkerij.")
    if not order.shipping_method or order.status != "processing":
        return gettext("Bij bestelling %(nummer)s kan het adres nu niet meer aangepast worden.") % {
            "nummer": nummer
        }
    zending = Zending.objects.for_tenant(tenant).filter(order=order, richting="heen").first()
    if zending is not None and zending.status != FOUT:
        return gettext("Bestelling %(nummer)s heeft al een label; het adres staat daar al op.") % {
            "nummer": nummer
        }
    return None


def vul_adres_aan(
    *, tenant: Any, order: Any, delen: dict[str, str], actor: Any, request: Any = None
) -> None:
    """Zet straat, huisnummer, toevoeging, postcode, plaats en de adresregel in één keer.

    Raises:
        AdresGeweigerd: andere bakkerij, geen open post-bestelling of al een label.
    """
    reden = adres_weigerreden(tenant, order)
    if reden:
        raise AdresGeweigerd(reden)
    oud = {veld: getattr(order, veld) or "" for veld in _VELDEN}
    toevoeging = delen.get("toevoeging", "")
    order.shipping_street = delen["straat"]
    order.shipping_house_number = delen["huisnummer"]
    order.shipping_house_number_suffix = toevoeging
    order.shipping_postcode = delen["postcode"]
    order.shipping_city = delen["plaats"]
    order.shipping_address_1 = " ".join(
        deel for deel in (delen["straat"], delen["huisnummer"], toevoeging) if deel
    )
    order.save(update_fields=[*_VELDEN, "updated_at"])
    if any(oud[veld] != (getattr(order, veld) or "") for veld in _VELDEN):
        _maak_mislukte_zending_los(tenant, order)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="order_adres_aangevuld",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or str(order.pk),
        changes={
            veld: {"old": oud[veld], "new": getattr(order, veld) or ""}
            for veld in _VELDEN
            if oud[veld] != (getattr(order, veld) or "")
        },
        request=request,
    )


def _maak_mislukte_zending_los(tenant: Any, order: Any) -> None:
    """Na "Label mislukt" kan de zending al bij de vervoerder bestaan (met het oude adres).

    De vervoerder neemt een bestaande zending met dezelfde referentie over, dus "Opnieuw
    proberen" zou het oude adres op het label zetten. Daarom: extern id weg en een nieuwe
    referentie, zodat de volgende poging een nieuwe zending met het nieuwe adres maakt.
    """
    from django.utils import timezone

    from integrations.models import Zending
    from integrations.vervoerders.base import FOUT

    # Ook zonder extern id: na een time-out kan de zending bij de vervoerder toch bestaan.
    zending = (
        Zending.objects.for_tenant(tenant).filter(order=order, richting="heen", status=FOUT).first()
    )
    if zending is None:
        return
    zending.extern_id = ""
    zending.barcode = ""
    zending.track_url = ""
    zending.referentie = f"{order.order_number or order.pk}-heen-{timezone.now():%H%M%S}"
    zending.save(update_fields=["extern_id", "barcode", "track_url", "referentie", "updated_at"])
