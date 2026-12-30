"""Verzend- en retourbeleid voor de winkelpagina's en de productfeed.

Zelfde bron als de checkout (docs/features/verzenden-per-post.md): de verzendproducten per soort
(zelfde rekenwijze als ``shipping_fee_for_display``), de rekenregel brievenbuspakje of pakket (``bepaal_verzending``)
en de drempel voor gratis verzending. Per zak één bedrag: wat deze zak alleen kost om te
versturen. Retour: 14 dagen bedenktijd (wettelijk bij verkoop op afstand); de klant betaalt de
terugzending, met het tarief van het retourlabel als dat er is (3 nov, "1a").
Levertijd (``deliveryTime``): de tijd tot verzending volgt dezelfde bestelgrens als de checkout
(``eerstvolgende_verzenddag``: algemene besteltermijn, of de langere termijn van het product),
op de verzenddagen van de bakkerij; onderweg 1 tot 2 werkdagen (PostNL, 9 nov, "1a").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Prefetch

from core.services.bestelproces import ShippingFeeDisplay
from orders.services.verzendquote import verzendregel
from orders.services.verzendsoort import VerzendInstellingen, bepaal_verzending
from pricing.services import get_effective_cutoff, get_effective_thresholds
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product, ProductPrice

if TYPE_CHECKING:
    from core.models import Tenant

BEDENKTIJD_DAGEN = 14
LAND = "NL"
_SOORTEN = ("brievenbuspakje", "pakket", "retourlabel")
ONDERWEG_WERKDAGEN = (1, 2)  # PostNL pakket en brievenbuspakje binnen Nederland
_WEEKDAGEN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass
class Verzendbeleid:
    instellingen: VerzendInstellingen
    drempel_incl: Decimal | None
    tarief: dict[str, Decimal] = field(default_factory=dict)
    retour_incl: Decimal | None = None
    verzenddagen: list[int] = field(default_factory=list)  # ISO-weekdagen
    bestelgrens_dagen: int = 0
    # Per soort de prijs zoals de checkout hem rekent, voor meer pakketten (``totaal``).
    prijzen: dict[str, ShippingFeeDisplay] = field(default_factory=dict)

    def levertijd(self, hoofd: Product, zak: Product) -> dict[str, Any] | None:
        """``ShippingDeliveryTime`` voor deze zak, of None zonder verzenddagen.

        Tijd tot verzending in werkdagen: de besteltermijn (de langste van bakkerij en
        product, net als ``langste_levertijd`` in de checkout), tot één dag meer wie na de
        bestelgrens bestelt. Werkdagen = de verzenddagen van de bakkerij.
        """
        if not self.verzenddagen:
            return None
        termijn = max(
            self.bestelgrens_dagen,
            zak.min_order_cutoff_days or 0,  # eigen termijn; de ouder is hoofd (geen extra query)
            hoofd.effective_min_order_cutoff_days() or 0,
        )
        snel, traag = ONDERWEG_WERKDAGEN
        return {
            "@type": "ShippingDeliveryTime",
            "handlingTime": _dagen(termijn, termijn + 1),
            "transitTime": _dagen(snel, traag),
            "businessDays": {
                "@type": "OpeningHoursSpecification",
                "dayOfWeek": [
                    f"https://schema.org/{_WEEKDAGEN[d - 1]}"
                    for d in sorted(self.verzenddagen)
                    if 1 <= d <= 7
                ],
            },
        }

    def kosten(self, hoofd: Product, zak: Product, prijs_incl: Decimal) -> Decimal | None:
        """Verzendkosten van één zak, of None als die niet per post kan of geen tarief heeft.

        ``zak`` is het hoofdproduct zelf of een variant ervan (die erft het brievenbusgetal
        via ``verzendregel``; de ouder komt uit de prefetch, geen extra query).
        """
        if hoofd.niet_per_post:
            return None
        uitkomst = bepaal_verzending(
            [verzendregel(zak, 1)],
            self.instellingen,
            fulfilment_type="delivery",
            subtotaal_incl=prijs_incl,
            drempel_incl=self.drempel_incl,
        )
        if uitkomst.gratis:
            return Decimal("0.00")
        tarief = self.tarief.get(uitkomst.soort or "")
        if not tarief:
            # Brievenbuspakje zonder eigen tarief gaat als één pakket (zoals de checkout).
            return self.tarief.get("pakket")
        prijs = self.prijzen.get(uitkomst.soort or "")
        if uitkomst.pakketten == 1 or prijs is None:
            return tarief
        # Zware zak: meer pakketten op gewicht (``pakket_max_gram``), gerekend als de
        # verzendregel van de order (ook bij een categorie die excl btw toont).
        return prijs.totaal(uitkomst.pakketten)


def laad_verzendbeleid(tenant: Tenant) -> Verzendbeleid:
    """Tarieven incl btw per soort voor een bezoeker zonder account, in twee queries.

    Zelfde keuze en rekenwijze als ``verzendproduct_voor`` en ``shipping_fee_for_display``:
    het actieve verzendproduct met de laagste pk per soort, de prijs van de standaardcategorie,
    incl btw als die categorie prijzen incl toont.
    """
    verzendproducten = (
        Product.objects.for_tenant(tenant)
        .filter(is_shipping_fee=True, is_active=True, shipping_kind__in=_SOORTEN)
        .select_related("vat_category")
        .prefetch_related(Prefetch("prices", ProductPrice.objects.select_related("category")))
        .order_by("pk")
    )
    standaard: PriceCategory | None = None
    tarief: dict[str, Decimal] = {}
    prijzen: dict[str, ShippingFeeDisplay] = {}
    for product in verzendproducten:
        prijs = next((p for p in product.prices.all() if p.category.is_default), None)
        if product.shipping_kind in tarief or prijs is None:
            continue
        standaard = prijs.category
        bedrag = prijs.price
        btw = product.vat_category.rate if product.vat_category else Decimal("0")
        if standaard.display_incl_vat:
            bedrag = price_excl_to_incl(bedrag, btw)
        tarief[product.shipping_kind] = quantize_for_display(bedrag)
        prijzen[product.shipping_kind] = ShippingFeeDisplay(
            price=tarief[product.shipping_kind],
            vat_rate=btw,
            price_excl=prijs.price,
            display_incl_vat=standaard.display_incl_vat,
        )
    return Verzendbeleid(
        instellingen=VerzendInstellingen.van_tenant(tenant),
        drempel_incl=get_effective_thresholds(tenant, standaard).free_shipping_threshold,
        tarief=tarief,
        retour_incl=tarief.pop("retourlabel", None),
        verzenddagen=list(tenant.verzenddagen or []),
        bestelgrens_dagen=get_effective_cutoff(tenant, standaard).order_cutoff_days,
        prijzen=prijzen,
    )


def _dagen(minimaal: int, maximaal: int) -> dict[str, Any]:
    return {
        "@type": "QuantitativeValue",
        "minValue": minimaal,
        "maxValue": maximaal,
        "unitCode": "DAY",
    }


def verzend_jsonld(bedrag: Decimal, levertijd: dict[str, Any] | None = None) -> dict[str, Any]:
    """``OfferShippingDetails`` voor Google merchant listings, met levertijd als die er is."""
    details: dict[str, Any] = {
        "@type": "OfferShippingDetails",
        "shippingRate": {"@type": "MonetaryAmount", "value": str(bedrag), "currency": "EUR"},
        "shippingDestination": {"@type": "DefinedRegion", "addressCountry": LAND},
    }
    if levertijd:
        details["deliveryTime"] = levertijd
    return details


def niet_verzonden_jsonld() -> dict[str, Any]:
    """``OfferShippingDetails`` voor vers brood en gebak (``niet_per_post``): gaat niet per post.

    Search Console meldde "Missing field shippingDetails" (13 nov) voor het verse brood; zonder
    verzendbeleid kan Google niet zien dat het bewust alleen af te halen of te bezorgen is.
    """
    return {
        "@type": "OfferShippingDetails",
        "doesNotShip": True,
        "shippingDestination": {"@type": "DefinedRegion", "addressCountry": LAND},
    }


def geen_retour_jsonld() -> dict[str, Any]:
    """``MerchantReturnPolicy`` voor bederfelijke waren: geen bedenktijd (voorwaarden art. 5a)."""
    return {
        "@type": "MerchantReturnPolicy",
        "applicableCountry": LAND,
        "returnPolicyCategory": "https://schema.org/MerchantReturnNotPermitted",
    }


def retour_jsonld(beleid: Verzendbeleid) -> dict[str, Any]:
    """``MerchantReturnPolicy``: 14 dagen, per post, de klant betaalt de terugzending."""
    retour: dict[str, Any] = {
        "@type": "MerchantReturnPolicy",
        "applicableCountry": LAND,
        "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
        "merchantReturnDays": BEDENKTIJD_DAGEN,
        "returnMethod": "https://schema.org/ReturnByMail",
    }
    if beleid.retour_incl is not None:
        retour["returnFees"] = "https://schema.org/ReturnShippingFees"
        retour["returnShippingFeesAmount"] = {
            "@type": "MonetaryAmount",
            "value": str(beleid.retour_incl),
            "currency": "EUR",
        }
    else:
        retour["returnFees"] = "https://schema.org/ReturnFeesCustomerResponsibility"
    return retour
