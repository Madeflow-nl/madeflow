"""Centrale bron voor de keuzes van een product (ADR-0025, docs/features/keuzelijsten.md).

Elke lezer (bestelregel, webshop, backoffice-picker, herhaalorders, kassa) vraagt hier welke
keuzelijsten een product heeft en of een gekozen set klopt. Keuzes hangen via de koppeling aan
een product, niet meer via ``ProductOption.product``. Een variant gebruikt de lijsten van zijn
hoofdproduct, net als de oude opties.

De meerprijs komt uit ``pricing.services.resolve_option_adjustment`` (de enige waarheid); een
keuze die voor de prijscategorie uit staat, bestaat voor die klant niet.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _

from pricing.utils import quantize_for_display
from products.models import Product, ProductKeuzelijst, ProductOption

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import PriceCategory


class KeuzeFout(ValueError):
    """De gekozen keuzes kloppen niet met de koppeling; de tekst is voor de gebruiker."""


@dataclass(frozen=True)
class Keuze:
    optie: ProductOption
    meerprijs: Decimal  # excl btw, voor de gevraagde prijscategorie

    @property
    def id(self) -> int:
        return int(self.optie.pk)


@dataclass(frozen=True)
class LijstMetKeuzes:
    koppeling: ProductKeuzelijst
    keuzes: tuple[Keuze, ...]

    @property
    def lijst_id(self) -> int:
        return int(self.koppeling.lijst_id)

    @property
    def naam(self) -> str:
        return self.koppeling.lijst.naam


@dataclass(frozen=True)
class GekozenKeuze:
    optie: ProductOption
    aantal: int
    koppeling: ProductKeuzelijst


def hoofdproduct(product: Product) -> Product:
    """Het product waar de lijsten aan hangen: het hoofdproduct bij een variant."""
    return product.parent if product.parent_id and product.parent else product


def _meerprijs(optie: ProductOption, categorie: PriceCategory | None) -> Decimal | None:
    from pricing.services import resolve_option_adjustment

    if categorie is None:
        return optie.price_adjustment
    return resolve_option_adjustment(optie, categorie)


def keuzes_voor(
    producten: Iterable[Product], categorie: PriceCategory | None
) -> dict[int, list[LijstMetKeuzes]]:
    """Per product-id de gekoppelde lijsten met hun actieve, beschikbare keuzes.

    Drie queries, ongeacht het aantal producten: koppelingen (met lijst), keuzes, en de
    prijsrijen per categorie. Lijsten in koppelvolgorde, keuzes in hun eigen volgorde.
    """
    producten = list(producten)
    if not producten:
        return {}
    tenants = {p.tenant_id for p in producten}
    if len(tenants) != 1:
        raise ValueError("keuzes_voor: producten van meer dan één zaak.")
    hoofd_van = {p.pk: hoofdproduct(p).pk for p in producten}
    koppelingen = list(
        ProductKeuzelijst.objects.filter(
            tenant_id=tenants.pop(), product_id__in=set(hoofd_van.values())
        )
        .select_related("lijst")
        .order_by("volgorde", "id")
    )
    opties = (
        ProductOption.objects.filter(lijst_id__in={k.lijst_id for k in koppelingen}, is_active=True)
        .prefetch_related("category_prices")
        .order_by("display_order", "name", "id")
    )
    per_lijst: dict[int, list[Keuze]] = defaultdict(list)
    for optie in opties:
        meerprijs = _meerprijs(optie, categorie)
        if meerprijs is not None:
            per_lijst[int(optie.lijst_id)].append(Keuze(optie=optie, meerprijs=meerprijs))
    per_hoofd: dict[int, list[LijstMetKeuzes]] = defaultdict(list)
    for k in koppelingen:
        per_hoofd[int(k.product_id)].append(
            LijstMetKeuzes(koppeling=k, keuzes=tuple(per_lijst[int(k.lijst_id)]))
        )
    return {pid: per_hoofd.get(hoofd, []) for pid, hoofd in hoofd_van.items()}


def keuzes_op_ids(
    tenant: Tenant, product: Product, ids: Iterable[int], *, alleen_actief: bool = True
) -> list[ProductOption]:
    """De keuzes met deze id's die via een koppeling bij het product horen.

    Vervangt ``ProductOption.objects.filter(product=...)``: eigendom loopt via de koppeling en de
    zaak. Een id van een ander product of een andere zaak valt weg; de aanroeper vergelijkt de
    lengte als hij moet weigeren.
    """
    ids = set(ids)
    if not ids:
        return []
    qs = ProductOption.objects.filter(
        pk__in=ids,
        lijst__tenant=tenant,
        lijst__koppelingen__product=hoofdproduct(product),
    )
    if alleen_actief:
        qs = qs.filter(is_active=True)
    return list(qs.select_related("lijst").prefetch_related("category_prices").distinct())


def horen_bij(product: Product, opties: Iterable[ProductOption]) -> bool:
    """True als elke keuze in een lijst zit die aan (het hoofdproduct van) het product hangt.

    Snel pad zonder query: een optie met ``product`` van dit product (of zijn hoofdproduct) zit
    in de eigen lijst "Opties" van dat product. Alleen gedeelde keuzes vragen de koppelingen op.
    """
    eigen = {product.pk, product.parent_id} - {None}
    opties = [o for o in opties if o.product_id not in eigen]
    if not opties:
        return True
    lijsten = set(
        ProductKeuzelijst.objects.filter(
            tenant_id=product.tenant_id, product=hoofdproduct(product)
        ).values_list("lijst_id", flat=True)
    )
    return all(o.lijst_id in lijsten for o in opties)


def valideer_keuzes(
    product: Product,
    categorie: PriceCategory | None,
    gekozen: Sequence[tuple[int, int]],
    *,
    balie: bool = False,
) -> list[GekozenKeuze]:
    """Controleer ``[(keuze_id, aantal)]`` tegen de koppelingen; fail-closed.

    Weigert (``KeuzeFout``): een keuze die niet bij het product hoort, uit staat of voor de
    categorie niet beschikbaar is; aantal onder 1; herhaling waar dat niet mag; boven ``max``;
    onder ``min``. Een verplichte lijst met precies één keuze wordt vanzelf gekozen (de coupe
    met "1 persoon"). Op een balietoestel worden lijsten met ``niet_aan_balie`` niet geëist.
    """
    lijsten = keuzes_voor([product], categorie)[product.pk]
    aantallen = _tel(gekozen, {k.id for lijst in lijsten for k in lijst.keuzes})
    uitkomst: list[GekozenKeuze] = []
    for lijst in lijsten:
        uitkomst += _controleer_lijst(lijst, aantallen, balie=balie)
    return uitkomst


def _tel(gekozen: Sequence[tuple[int, int]], bekend: set[int]) -> Counter[int]:
    """Aantal per keuze; weigert aantal onder 1 en een keuze die niet bij het product hoort."""
    aantallen: Counter[int] = Counter()
    for keuze_id, aantal in gekozen:
        if aantal < 1:
            raise KeuzeFout(_("Een keuze moet minstens één keer gekozen worden."))
        if keuze_id not in bekend:
            raise KeuzeFout(_("Deze keuze hoort niet (meer) bij dit product."))
        aantallen[keuze_id] += aantal
    return aantallen


def _controleer_lijst(
    lijst: LijstMetKeuzes, aantallen: Counter[int], *, balie: bool
) -> list[GekozenKeuze]:
    """Min, max en herhaling van één koppeling; vult een verplichte enige keuze zelf in."""
    k = lijst.koppeling
    hier = [(keuze, aantallen[keuze.id]) for keuze in lijst.keuzes if aantallen[keuze.id]]
    if not hier and k.min > 0 and len(lijst.keuzes) == 1:
        hier = [(lijst.keuzes[0], k.min)]
    totaal = sum(n for _keuze, n in hier)
    if not k.herhaling_mag and any(n > 1 for _keuze, n in hier):
        raise KeuzeFout(_("%(lijst)s: elke keuze mag maar één keer.") % {"lijst": lijst.naam})
    if totaal > k.max:
        raise KeuzeFout(
            _("%(lijst)s: kies er hoogstens %(max)s.") % {"lijst": lijst.naam, "max": k.max}
        )
    if totaal < k.min and not (balie and k.niet_aan_balie):
        raise KeuzeFout(
            _("%(lijst)s: kies er minstens %(min)s.") % {"lijst": lijst.naam, "min": k.min}
        )
    return [GekozenKeuze(optie=keuze.optie, aantal=n, koppeling=k) for keuze, n in hier]


def keuzelijsten_json(lijsten: list[LijstMetKeuzes], vat_rate: Decimal) -> list[dict[str, Any]]:
    """De lijsten van één product zoals het keuzeblad van de kassa ze leest (meerprijs incl.)."""
    return [
        {
            "lijst_id": lijst.lijst_id,
            "naam": lijst.naam,
            "min": lijst.koppeling.min,
            "max": lijst.koppeling.max,
            "herhaling": lijst.koppeling.herhaling_mag,
            "niet_aan_balie": lijst.koppeling.niet_aan_balie,
            "keuzes": [
                {
                    "id": keuze.id,
                    "naam": keuze.optie.name,
                    "getal": keuze.optie.getal,
                    "kleur": keuze.optie.kleur,
                    "meerprijs_incl": str(quantize_for_display(keuze.meerprijs * (1 + vat_rate))),
                }
                for keuze in lijst.keuzes
            ],
        }
        for lijst in lijsten
        if lijst.keuzes
    ]
