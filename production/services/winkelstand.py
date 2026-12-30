"""Winkelstand: per brood wat er vandaag ligt, gereserveerd is en vrij te koop is.

    ligt er      = gebakken - verkocht + gecorrigeerd - afgeboekt
    vrij         = ligt er - gereserveerd

- **Gepland** is het plan van de dag: het vastgelegde totaal als het deeg
  vastligt, anders besteld plus winkel-extra. Kassaverkoop telt nooit als
  besteld, anders zou elke verkoop het plan ophogen.
- **Gebakken** is wat de ovenwekker voor dit brood meldde (``GemeldeBak``,
  ADR-0017). Zolang er voor een brood niets gemeld is, telt het plan.
- **Verkocht** is alles wat de deur uit is: kassaverkoop en afgehaalde
  bestellingen (status ``completed``) met deze dag als bakdag.
- **Gereserveerd** is wat voor bestellingen van vandaag nog klaarligt
  (``processing`` en de klaar-statussen).

- **Gecorrigeerd** is de som van de tellingen van vandaag: de bakker telt wat er
  ligt en het verschil met de berekende stand wordt een ``StockCorrection``
  (omlaag is derving, zodat het in het bestaande dervingbeeld landt).

- **Afgeboekt** is wat bij de dagafsluiting als over is geboekt
  (``kassa.Leftover``, met de hand of automatisch na sluitingstijd): dat brood
  ligt niet meer in de winkel.

- **Maak-artikelen met een doorlopende voorraad** (recept met ``houd_voorraad``,
  zoals kokosmakronen) worden niet per dag gebakken: wat er ligt is wat hun pot
  zegt na de laatste telling. Voor hen is gebakken zo gekozen dat vrij gelijk is
  aan de pot-stand na de bestellingen van vandaag, min lopende online
  vastleggingen. Ze staan in de stand zodra er iets ligt, ook zonder plan.
  Ingekochte artikelen (product-opt-in, zoals een mes of koffie) blijven buiten
  beeld: dat is geen brood van vandaag.

Een negatieve stand komt door als negatief getal: er is dan meer verkocht dan
geteld en de bakker moet dat kunnen zien. Zie ``docs/features/winkelpot.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext as _

from core.constants import ORDER_STATUS_COMPLETED, ORDER_STATUS_PENDING
from core.services.activity_log import log_activity
from orders.models import OrderLine
from orders.models.order import OrderCreatedVia
from production.models import CorrectieRichting, StockCorrection
from production.services.bereide_stand import KASSA, winkel_extra
from production.services.gemelde_bak import gebakken_per_product
from production.services.order_scope import relevant_production_order_lines
from products.models import Product
from products.services.stock_layer import weergavenaam
from recipes.constants import Uitgang

if TYPE_CHECKING:
    from datetime import date, datetime

    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser, User
    from django.http import HttpRequest

    from core.models import Tenant


@dataclass(frozen=True)
class WinkelRegel:
    """De stand van een brood op een dag."""

    product_id: int
    naam: str
    gepland: int
    gebakken: int
    gemeld: bool
    verkocht: int
    gereserveerd: int
    gecorrigeerd: int = 0
    afgeboekt: int = 0

    @property
    def ligt_er(self) -> int:
        return self.gebakken - self.verkocht + self.gecorrigeerd - self.afgeboekt

    @property
    def vrij(self) -> int:
        return self.ligt_er - self.gereserveerd


def vastgelegd_online(tenant: Tenant, dag: date, nu: datetime) -> dict[int, int]:
    """Per product wat lopende online reserveringen (nog onbetaald) voor *dag* vasthouden."""
    rijen = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__status=ORDER_STATUS_PENDING,
            order__production_date=dag,
            order__online_reservering__vast_tot__gt=nu,
            product__isnull=False,
        )
        .values("product_id")
        .annotate(aantal=Sum("quantity"))
    )
    return {rij["product_id"]: rij["aantal"] for rij in rijen}


def _pot_vrij_vandaag(tenant: Tenant, dag: date) -> dict[int, int]:
    """Per maak-artikel met doorlopende voorraad: wat de pot na de bestellingen van *dag* vrij heeft.

    Alleen de recept-poort (``houd_voorraad`` en ``uitgang=verkoop``); de product-opt-in
    van ingekochte artikelen hoort niet in de winkelstand. De horizon stopt op *dag*:
    het venster gaat over wat er vandaag ligt, een bestelling voor volgende week
    wordt dan opnieuw gemaakt. Op de teldag telt ook wat al besteld was maar nog
    klaarligt als niet meer vrij, net als bij de muur.
    """
    from production.services.stock_estimate import bulk_voorraad_delen

    ids = list(
        Product.objects.filter(
            tenant=tenant, recipe__houd_voorraad=True, recipe__uitgang=Uitgang.VERKOOP
        ).values_list("id", flat=True)
    )
    if not ids:
        return {}
    delen = bulk_voorraad_delen(
        tenant, {pk: [pk] for pk in ids}, dag, tel_openstaand_op_teldag=True
    )
    return {pk: deel.beschikbaar_gemaakt - deel.geclaimd for pk, deel in delen.items()}


def _zichtbaar(
    gepland: dict[int, int], gemeld: dict[int, int], pot_vrij: dict[int, int]
) -> set[int]:
    """Wat in de stand hoort: een plan, een gemelde bak, of iets vrij in de pot."""
    met_plan = {pk for pk, aantal in gepland.items() if aantal > 0}
    in_pot = {pk for pk, vrij in pot_vrij.items() if vrij > 0}
    return met_plan | set(gemeld) | in_pot


def _gebakken(
    gepland: dict[int, int],
    gemeld: dict[int, int],
    pot_vrij: dict[int, int],
    klaar_voor_orders: dict[int, int],
    verkocht: dict[int, int],
    afgeboekt: dict[int, int],
) -> dict[int, int]:
    """Gebakken per product: de gemelde bakken, anders het plan, en voor pot-artikelen de pot.

    Een pot-artikel wordt teruggerekend zodat de stand met de pot klopt: ligt er =
    pot-vrij + wat voor bestellingen klaarligt, vrij = pot-vrij min lopende online
    vastleggingen.
    """
    gebakken = {pk: gemeld.get(pk, aantal) for pk, aantal in gepland.items()}
    for pk, vrij in pot_vrij.items():
        gebakken[pk] = (
            vrij + klaar_voor_orders.get(pk, 0) + verkocht.get(pk, 0) + int(afgeboekt.get(pk, 0))
        )
    return gebakken


def winkelstand(tenant: Tenant, dag: date, nu: datetime | None = None) -> list[WinkelRegel]:
    """De stand per brood dat vandaag gebakken wordt, op naam gesorteerd.

    Alleen producten met een plan of een gemelde bak voor *dag* komen terug: een mes dat over de
    kassa gaat is geen brood van vandaag. Query-budget: vast, los van het aantal
    broden.

    Een online reservering die nog op betaling wacht, telt als gereserveerd zolang haar
    vastlegging loopt (``vast_tot`` na *nu*); daarna niet meer, zonder opruimtaak.
    """
    # audit: geen gebruikersactie - readonly berekening voor het scherm
    from products.services.prepared_layer import bereide_dagtotalen

    besteld: dict[int, int] = {}
    verkocht: dict[int, int] = {}
    gereserveerd: dict[int, int] = {}
    rijen = (
        relevant_production_order_lines(tenant=tenant, date_from=dag, date_to=dag)
        .values("product_id", "order__status", "order__fulfilment_type", "order__created_via")
        .annotate(aantal=Sum("quantity"))
    )
    for rij in rijen:
        pk, aantal = rij["product_id"], rij["aantal"]
        # Reserveer direct neemt uit wat er al ligt, net als de kassa: dat hoogt het plan
        # niet op. Anders steeg 'ligt er' even hard als 'gereserveerd' en kwam het brood
        # na betaling weer vrij (koude blik 15 nov 2026).
        if (
            rij["order__fulfilment_type"] != KASSA
            and rij["order__created_via"] != OrderCreatedVia.VANDAAG_RESERVERING
        ):
            besteld[pk] = besteld.get(pk, 0) + aantal
        doel = verkocht if rij["order__status"] == ORDER_STATUS_COMPLETED else gereserveerd
        doel[pk] = doel.get(pk, 0) + aantal
    klaar_voor_orders = dict(gereserveerd)  # voor de pot-artikelen, zonder online vastlegging
    for pk, aantal in vastgelegd_online(tenant, dag, nu or timezone.now()).items():
        gereserveerd[pk] = gereserveerd.get(pk, 0) + aantal

    gepland = {pk: aantal for pk, aantal in besteld.items() if aantal > 0}
    for (pk, _dag), aantal in winkel_extra(tenant, dag, dag).items():
        gepland[pk] = gepland.get(pk, 0) + aantal
    kandidaten = sorted(set(gepland) | set(verkocht))
    for (pk, verkoopdag), vast in bereide_dagtotalen(tenant, kandidaten, [dag]).items():
        if verkoopdag == dag:  # de bereiding geeft ook haar andere verkoopdagen terug
            gepland[pk] = vast.totaal

    gemeld = gebakken_per_product(tenant, dag)
    for pk in gemeld:
        gepland.setdefault(pk, 0)  # gebakken zonder plan hoort er ook bij
    pot_vrij = _pot_vrij_vandaag(tenant, dag)
    zichtbaar = _zichtbaar(gepland, gemeld, pot_vrij)
    for pk in zichtbaar:
        gepland.setdefault(pk, 0)  # ligt in de pot, ook zonder bestelling van vandaag
    producten = Product.objects.filter(tenant=tenant, pk__in=list(gepland)).select_related("parent")
    # Tellingen van vandaag. Een artikel met een doorlopende voorraad corrigeert
    # in zijn eigen pot (stock_estimate); die rijen horen hier niet bij.
    gecorrigeerd = {
        rij["product_id"]: rij["som"]
        for rij in StockCorrection.objects.filter(
            tenant=tenant, correction_date=dag, product_id__in=list(gepland)
        )
        .exclude(product__houd_voorraad=True)
        .exclude(product__recipe__houd_voorraad=True)
        .values("product_id")
        .annotate(som=Sum("verschil"))
    }
    from kassa.models import Leftover

    afgeboekt = dict(
        Leftover.objects.filter(tenant=tenant, date=dag, product_id__in=list(gepland)).values_list(
            "product_id", "aantal_over"
        )
    )
    gebakken = _gebakken(gepland, gemeld, pot_vrij, klaar_voor_orders, verkocht, afgeboekt)

    regels = [
        WinkelRegel(
            product_id=product.pk,
            naam=weergavenaam(product),
            gepland=gepland[product.pk],
            gebakken=gebakken[product.pk],
            gemeld=product.pk in gemeld,
            verkocht=verkocht.get(product.pk, 0),
            gereserveerd=gereserveerd.get(product.pk, 0),
            gecorrigeerd=gecorrigeerd.get(product.pk, 0),
            afgeboekt=afgeboekt.get(product.pk, 0),
        )
        for product in producten
        if product.pk in zichtbaar
    ]
    return sorted(regels, key=lambda regel: regel.naam.lower())


@transaction.atomic
def corrigeer_winkelstand(
    tenant: Tenant,
    product: Product,
    dag: date,
    geteld: int,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> StockCorrection:
    """Zet "ligt er" van een brood op wat de bakker telt; het verschil wordt geboekt.

    Het verschil is ``geteld`` min de server-berekende stand, nooit een getal
    van de client. Omlaag is derving, omhoog is bijgemaakt. Fail-closed: een
    product van een andere bakkerij, een brood dat vandaag niet op de baklijst
    staat, een negatieve telling of een artikel met een doorlopende voorraad
    (dat corrigeert in zijn eigen pot) wordt geweigerd.
    """
    from production.services.stock_estimate import houdt_voorraad_bij

    if product.tenant_id != tenant.pk:
        raise ValidationError(_("Het product hoort bij een andere bakkerij."))
    if geteld < 0:
        raise ValidationError(_("Een telling kan niet onder nul liggen."))
    if houdt_voorraad_bij(product):
        raise ValidationError(_("Dit artikel heeft een eigen voorraad; corrigeer het daar."))
    regel = next((r for r in winkelstand(tenant, dag) if r.product_id == product.pk), None)
    if regel is None:
        raise ValidationError(_("Dit brood staat vandaag niet op de baklijst."))
    verschil = geteld - regel.ligt_er
    if verschil < 0:
        richting = CorrectieRichting.DERVING
    elif verschil > 0:
        richting = CorrectieRichting.BIJGEMAAKT
    else:
        richting = CorrectieRichting.GEEN
    correctie = StockCorrection.objects.create(
        tenant=tenant,
        product=product,
        recipe=None,
        correction_date=dag,
        geschatte_stand=regel.ligt_er,
        gecorrigeerde_stand=geteld,
        verschil=verschil,
        richting=richting,
        note="Telling winkelvoorraad",
        actor=cast("User | None", actor if (actor and actor.is_authenticated) else None),
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="voorraad_gecorrigeerd",
        target_type="stock_correction",
        target_id=correctie.pk,
        target_label=f"{regel.naam} ({dag.isoformat()})",
        changes={"ligt_er": {"old": regel.ligt_er, "new": geteld}},
        request=request,
    )
    return correctie
