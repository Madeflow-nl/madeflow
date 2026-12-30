"""Domein producten en voorraad van de brede agent-sleutel (ADR-0019, COMMIT_9).

Lezen: producten zoeken met voorraad en prijzen per prijsgroep. Schrijven: de voorraadstand
(groen, via ``zet_voorraad_stand``, met "Zet terug" zolang het product al voorraad hield) en een
prijs per prijsgroep (oranje-plus: altijd eerst een voorstel, via ``set_product_price``). Een prijs
is in de conventie van de prijsgroep: incl. btw als de groep incl. toont, anders excl.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from api.services.agent_lezen_beheer import LeesFout, Lezer
from core.models import Tenant
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product, ProductPrice
from products.services.pricing_write import set_product_price
from products.services.stock_write import huidig_voorraad_totaal, zet_voorraad_stand


class _ZoekParams(serializers.Serializer):  # type: ignore[misc]
    tekst = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")


class VoorraadParams(serializers.Serializer):  # type: ignore[misc]
    product_id = serializers.IntegerField(min_value=1)
    stand = serializers.IntegerField(min_value=0, max_value=100000)


class PrijsParams(serializers.Serializer):  # type: ignore[misc]
    product_id = serializers.IntegerField(min_value=1)
    prijsgroep = serializers.SlugField(max_length=50)
    prijs = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=Decimal("0"))


def _geldig(cls: type[serializers.Serializer], params: dict[str, Any]) -> dict[str, Any]:
    s = cls(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    return dict(s.validated_data)


def _product(tenant: Tenant, product_id: int) -> Product:
    product: Product | None = Product.objects.filter(
        tenant=tenant, pk=product_id, is_archived=False
    ).first()
    if product is None:
        raise ActieFout("Product niet gevonden.", 404)
    return product


def _getoonde_prijs(product: Product, prijs: ProductPrice) -> str:
    if prijs.category.display_incl_vat:
        tarief = product.vat_category.rate if product.vat_category else Decimal("0")
        return str(quantize_for_display(price_excl_to_incl(prijs.price, tarief)))
    return str(quantize_for_display(prijs.price))


# --- lezen ---


def zoek(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    s = _ZoekParams(data=params)
    if not s.is_valid():
        raise LeesFout("Ongeldige zoekopdracht.")
    qs = Product.objects.filter(tenant=tenant, is_archived=False).select_related("vat_category")
    if s.validated_data["tekst"]:
        qs = qs.filter(name__icontains=s.validated_data["tekst"])
    producten = list(qs.order_by("name")[:20])
    prijzen: dict[int, list[ProductPrice]] = {}
    for p in ProductPrice.objects.filter(product__in=producten).select_related("category"):
        prijzen.setdefault(p.product_id, []).append(p)
    return {
        "producten": [
            {
                "id": p.pk,
                "naam": p.name,
                "actief": p.is_active,
                "voorraad": huidig_voorraad_totaal(p, tenant) if p.houd_voorraad else None,
                "prijzen": {
                    pr.category.slug: _getoonde_prijs(p, pr) for pr in prijzen.get(p.pk, [])
                },
            }
            for p in producten
        ]
    }


# --- schrijven ---


def bereid_voorraad(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(VoorraadParams, params)
    product = _product(tenant, data["product_id"])
    oud = huidig_voorraad_totaal(product, tenant) if product.houd_voorraad else None
    voor = {"voorraad": oud, "houdt_voorraad": product.houd_voorraad}
    na = {"voorraad": data["stand"], "houdt_voorraad": True}

    def uitvoer() -> None:
        zet_voorraad_stand(tenant=tenant, product=product, stand=data["stand"], actor=None)

    oud_tekst = "geen voorraad bijgehouden" if oud is None else f"voorraad {oud}"
    zin = f"{product.name}: {oud_tekst} wordt voorraad {data['stand']}"
    return Voorbereid("products.Product", str(product.pk), voor, na, uitvoer, zin)


def terug_voorraad(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    if not voor.get("houdt_voorraad") or voor.get("voorraad") is None:
        raise ActieFout(
            "Dit product hield eerst geen voorraad bij; zet dat met de hand terug.", 400
        )
    return {"product_id": int(object_id), "stand": voor["voorraad"]}


def bereid_prijs(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(PrijsParams, params)
    product = _product(tenant, data["product_id"])
    groep = PriceCategory.objects.filter(tenant=tenant, slug=data["prijsgroep"]).first()
    if groep is None:
        raise ActieFout("Prijsgroep niet gevonden.", 404)
    bestaand = (
        ProductPrice.objects.filter(product=product, category=groep)
        .select_related("category")
        .first()
    )
    oud = _getoonde_prijs(product, bestaand) if bestaand else None
    nieuw = str(data["prijs"])
    soort = "incl. btw" if groep.display_incl_vat else "excl. btw"

    def uitvoer() -> None:
        if groep.display_incl_vat:
            set_product_price(product, groep, price_incl=data["prijs"])
        else:
            set_product_price(product, groep, price_excl=data["prijs"])

    zin = f"{product.name} ({groep.name}): prijs {oud or 'geen'} wordt {nieuw} {soort}"
    return Voorbereid(
        "products.ProductPrice",
        f"{product.pk}:{groep.slug}",
        {"prijs": oud},
        {"prijs": nieuw},
        uitvoer,
        zin,
    )


def terug_prijs(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    if voor.get("prijs") is None:
        raise ActieFout("Er was eerst geen prijs; haal hem met de hand weg.", 400)
    product_id, slug = object_id.split(":", 1)
    return {"product_id": int(product_id), "prijsgroep": slug, "prijs": voor["prijs"]}


agent_lezen_beheer.registreer("producten_beheer_zoeken", Lezer("producten", zoek))
agent_actie.registreer(
    "voorraad_zetten", Handler("producten", Kleur.GROEN, bereid_voorraad, terug_voorraad)
)
agent_actie.registreer(
    "prijs_wijzigen", Handler("producten", Kleur.ORANJE_PLUS, bereid_prijs, terug_prijs)
)
