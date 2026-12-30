"""Dagrapport van de kassa (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, zoals de Ventoso-demo).

Eén kassadag loopt van 06:00 tot 06:00 de volgende dag (een bakkerij of ijssalon verkoopt
daartussen niet; een late avond telt zo bij de dag zelf). Telt de kassaverkopen in een
omzet-status, nooit een gesplitste ouderbestelling, net als de andere rapporten. Gasten zijn de
som van de getallen uit een keuzelijst met getallen (bijv. "Personen"). Per categorie telt een
product bij zijn eerste categorie (laagste volgorde), zodat niets dubbel telt. Uitgebreidere
rapportage hoort in de backoffice. Vaste drie queries, ongeacht het aantal bonnen.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.translation import gettext as _

from core.constants import REVENUE_STATUSES
from orders.models import Order, OrderCreatedVia, OrderLine
from orders.services.daily_revenue import verdeling_gemengd
from payments.methode_naam import mollie_methode_naam, online_methode_van
from payments.models import Payment
from products.models import ProductCategory

if TYPE_CHECKING:
    from core.models import Tenant

DAG_BEGINT = time(6, 0)
CENT = Decimal("0.01")


@dataclass
class Rij:
    naam: str
    omzet: Decimal


@dataclass
class Dagrapport:
    dag: date
    van: datetime
    tot: datetime
    omzet: Decimal = Decimal("0.00")
    bonnen: int = 0
    gasten: int = 0
    per_uur: list[Rij] = field(default_factory=list)
    per_betaalwijze: list[Rij] = field(default_factory=list)
    per_categorie: list[Rij] = field(default_factory=list)
    per_medewerker: list[Rij] = field(default_factory=list)

    @property
    def per_gast(self) -> Decimal | None:
        return (self.omzet / self.gasten).quantize(CENT) if self.gasten else None

    @property
    def hoogste_uur(self) -> Decimal:
        return max((r.omzet for r in self.per_uur), default=Decimal("0"))


def kassadag_van(moment: datetime) -> date:
    """De kassadag van een moment: voor 06:00 hoort nog bij de dag ervoor."""
    lokaal = timezone.localtime(moment)
    return (lokaal - timedelta(hours=DAG_BEGINT.hour)).date()


def _grenzen(dag: date) -> tuple[datetime, datetime]:
    van = timezone.make_aware(datetime.combine(dag, DAG_BEGINT))
    return van, timezone.make_aware(datetime.combine(dag + timedelta(days=1), DAG_BEGINT))


def _gesorteerd(bedragen: dict[str, Decimal]) -> list[Rij]:
    return [
        Rij(naam, omzet.quantize(CENT))
        for naam, omzet in sorted(bedragen.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def _online_namen(orders: list[Order]) -> dict[int, str]:
    """Per order met een online (Mollie) betaling de echte methode, in één query."""
    ids = [o.pk for o in orders if o.payment_method == "mollie"]
    if not ids:
        return {}
    betalingen: dict[int, list[Payment]] = defaultdict(list)
    for payment in Payment.objects.filter(order_id__in=ids, status="paid"):
        if payment.order_id is not None:
            betalingen[payment.order_id].append(payment)
    return {pk: mollie_methode_naam(online_methode_van(lijst)) for pk, lijst in betalingen.items()}


def maak_dagrapport(tenant: Tenant, dag: date) -> Dagrapport:
    """Het dagrapport van één kassadag van deze zaak."""
    # audit: geen gebruikersactie - alleen lezen voor het rapport
    van, tot = _grenzen(dag)
    rapport = Dagrapport(dag=dag, van=van, tot=tot)
    orders = list(
        Order.objects.for_tenant(tenant)
        .filter(
            created_via=OrderCreatedVia.KASSA,
            status__in=REVENUE_STATUSES,
            order_date__gte=van,
            order_date__lt=tot,
        )
        .exclude(is_split_parent=True)
        .select_related("kassa_medewerker")
        .only(
            "pk",
            "total",
            "order_date",
            "payment_method",
            "kassa_toestel_naam",
            "kassa_medewerker__first_name",
            "kassa_medewerker__username",
        )
    )
    if not orders:
        return rapport
    labels: dict[str, Any] = dict(Order.PAYMENT_METHOD_CHOICES)
    online = _online_namen(orders)
    gemengd = verdeling_gemengd(orders)
    per_uur: dict[int, Decimal] = defaultdict(Decimal)
    betaal: dict[str, Decimal] = defaultdict(Decimal)
    mensen: dict[str, Decimal] = defaultdict(Decimal)
    for order in orders:
        totaal = Decimal(order.total or 0)
        rapport.omzet += totaal
        per_uur[timezone.localtime(order.order_date).hour] += totaal
        # In delen betaald: elke betaalwijze haar eigen deel (splitsen).
        delen = gemengd.get(order.pk) or {order.payment_method: totaal}
        for methode, deel in delen.items():
            if methode == "mollie":
                naam = online.get(order.pk) or mollie_methode_naam("")
            else:
                naam = str(labels.get(methode, methode or _("Onbekend")))
            betaal[naam] += deel
        mens = order.kassa_medewerker
        naam = (mens.first_name or mens.username) if mens else _("Onbekend")
        if order.kassa_toestel_naam:
            naam = f"{naam} · {order.kassa_toestel_naam}"
        mensen[naam] += totaal
    rapport.bonnen = len(orders)
    rapport.omzet = rapport.omzet.quantize(CENT)
    uren = sorted(per_uur)
    rapport.per_uur = [
        Rij(f"{uur:02d}", per_uur.get(uur, Decimal("0")).quantize(CENT))
        for uur in range(uren[0], uren[-1] + 1)
    ]
    rapport.per_betaalwijze = _gesorteerd(betaal)
    rapport.per_medewerker = _gesorteerd(mensen)
    rapport.gasten, rapport.per_categorie = _regels(tenant, [o.pk for o in orders])
    return rapport


def _regels(tenant: Tenant, order_ids: list[int]) -> tuple[int, list[Rij]]:
    """Gasten (som van de getallen) en de omzet per eerste categorie van het product."""
    regels = list(
        OrderLine.objects.filter(order_id__in=order_ids).values_list(
            "product_id", "quantity", "total_price", "total_tax", "selected_options"
        )
    )
    eerste: dict[int, str] = {}
    for product_id, naam in (
        ProductCategory.objects.for_tenant(tenant)
        .filter(products__id__in={r[0] for r in regels if r[0]})
        .order_by("-display_order", "-name")
        .values_list("products__id", "name")
    ):
        eerste[product_id] = naam  # laatste schrijft wint: de laagste volgorde blijft staan
    gasten = 0
    per_cat: dict[str, Decimal] = defaultdict(Decimal)
    for product_id, aantal, excl, btw, opties in regels:
        per_cat[eerste.get(product_id, _("Overig"))] += Decimal(excl or 0) + Decimal(btw or 0)
        for optie in opties or []:
            if optie.get("getal") is not None:
                gasten += int(optie.get("aantal") or 1) * int(aantal or 1) * int(optie["getal"])
    return gasten, _gesorteerd(per_cat)
