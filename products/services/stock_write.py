"""De ene handeling waarmee de bakker een artikel op voorraad legt.

"Op voorraad: 5" invullen is twee dingen tegelijk: de opt-in aanzetten en het
ijkpunt zetten. Die twee horen onlosmakelijk bij elkaar. Zou alleen de vlag
aangaan, dan staat het artikel meteen op nul (er is niets ingelegd) en verdwijnt
het stil uit de winkel. Fail-closed is daar juist, maar het mag niet per ongeluk
gebeuren.

Deze module ligt tussen de leeskant (``stock_layer.py``) en de schrijfkant
(``boek_voorraad_correctie``) in, zodat geen van beide van de ander hoeft te
weten.

Voorraad hoort bij het product zelf, bij een variant dus bij de variant (sinds
28 sep 2026, zie ``docs/features/voorraad-ingekochte-artikelen.md`` "Voorraad per
variant"). Een hoofdproduct met varianten wordt niet los verkocht en houdt dus
geen voorraad.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.services.activity_log import log_activity
from production.services.stock_estimate import boek_voorraad_correctie
from products.services.stock_layer import voorraad_delen

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from production.models import StockCorrection
    from products.models import Product


HOOFDPRODUCT_MET_VARIANTEN = "Zet voorraad aan op de varianten, niet op het hoofdproduct."
VOORRAAD_EERST_UIT = (
    "Dit product houdt zelf voorraad bij. Zet de voorraad eerst uit; daarna kun je "
    "varianten toevoegen en per variant voorraad aanzetten."
)


def is_hoofdproduct_met_varianten(product: Product) -> bool:
    """Of *product* varianten heeft die verkocht worden; dan houdt het zelf geen voorraad."""
    return product.parent_id is None and product.variants.filter(is_archived=False).exists()


def huidig_voorraad_totaal(product: Product, tenant: Tenant) -> int:
    """Wat er volgens het systeem op de plank ligt: ijkpunt plus inleg daarna.

    Dit is het getal dat in het veld "Op voorraad" staat, niet het getal in de
    badge: die trekt de openstaande claims er nog van af.

    Leest bewust ``voorraad_delen`` en niet ``stock_layer``: die laatste geeft
    None zodra de bakkerij-vlag uit staat, en dan zou de idempotentie-grendel
    hieronder nooit aanslaan. Gevolg was dat elke opslag van het productformulier
    met de vlag uit de voorraad nulde en dat verschil als derving boekte.
    """
    return voorraad_delen(product, tenant).beschikbaar_gemaakt


def zet_voorraad_stand(
    *,
    tenant: Tenant,
    product: Product,
    stand: int,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> StockCorrection | None:
    """Zet opt-in en ijkpunt in EEN handeling; geeft de correctie terug, of None.

    Waarheids-contract: na afloop houdt *product* voorraad bij EN staat er een
    ijkpunt waarvandaan de teller verder loopt. De vlag gaat nooit aan zonder
    ijkpunt.

    Idempotent: verandert er niets (de vlag stond al aan en *stand* is precies
    wat er nu volgens het systeem ligt), dan gebeurt er niets en komt er ``None``
    terug. Zonder die grendel zou elke keer opslaan van het productformulier een
    vers ijkpunt boeken, en dat schuift het telvenster op: de verkoop van vandaag
    valt er dan buiten en de teller springt omhoog.

    De correctie zelf loopt via ``boek_voorraad_correctie``, met zijn eigen
    fail-closed gate en ``log_activity``. Een verschil omlaag telt daar als
    derving; dat is precies de bedoeling, ook bij non-food.

    Fail-closed vangnet voor de serializer: op een hoofdproduct met varianten
    weigert deze functie met ``ValidationError``. De vlag en het ijkpunt gaan op
    het product zelf, bij een variant dus op de variant.
    """
    if is_hoofdproduct_met_varianten(product):
        raise ValidationError(HOOFDPRODUCT_MET_VARIANTEN)
    if not product.houd_voorraad:
        # Staat het hoofdproduct nog los in een vaste bestelling, dan maakt
        # voorraad op de variant die afspraak onbestelbaar (bestelbaar.py).
        from products.services.bestelbaar import los_in_vaste_bestelling

        melding = los_in_vaste_bestelling(product)
        if melding is not None:
            raise ValidationError(melding)
    if product.houd_voorraad and huidig_voorraad_totaal(product, tenant) == stand:
        return None

    if not product.houd_voorraad:
        product.houd_voorraad = True
        product.save(update_fields=["houd_voorraad", "updated_at"])
        # De opt-in is een eigen gebruikersactie: hij zet een verkoopmuur aan.
        # De correctie hieronder logt zijn eigen regel (het ijkpunt); die twee
        # zeggen iets anders en horen allebei in het spoor.
        log_activity(
            tenant=tenant,
            actor=actor,
            action="voorraad_opt_in_aangezet",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            request=request,
        )

    return boek_voorraad_correctie(
        tenant=tenant,
        product=product,
        correction_date=timezone.localdate(),
        gecorrigeerde_stand=stand,
        actor=actor,
        note="Voorraad gezet op het productformulier",
        request=request,
    )
