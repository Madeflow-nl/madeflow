"""Domein planning van de brede agent-sleutel (ADR-0019, COMMIT_11).

Twee dagafwijkingen, allebei groen en exact terug te zetten: de daglimiet van een product voor
één afhaaldag (``set_daily_capacity_override``; leeg = vaste limiet geldt weer) en de kilo's van
een deegpot voor één bakdag (``set_day_kilos``; leeg = weekschema geldt weer). Agenda,
tijdsblokken en dichtdagen zitten er nog niet in: die hebben nog geen losse service.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from api.services.agent_lezen_beheer import Lezer
from core.models import Tenant
from products.models import DailyCapacityOverride, DoughPool, DoughPoolOverride, Product
from products.services.capacity_override import set_daily_capacity_override
from products.services.dough_pool_admin import set_day_kilos


class DaglimietParams(serializers.Serializer):  # type: ignore[misc]
    product_id = serializers.IntegerField(min_value=1)
    datum = serializers.DateField()
    limiet = serializers.IntegerField(min_value=0, max_value=100000, allow_null=True)


class DeegpotParams(serializers.Serializer):  # type: ignore[misc]
    deegpot_id = serializers.IntegerField(min_value=1)
    datum = serializers.DateField()
    kilos = serializers.DecimalField(
        max_digits=7, decimal_places=2, min_value=Decimal("0"), allow_null=True
    )


def _geldig(cls: type[serializers.Serializer], params: dict[str, Any]) -> dict[str, Any]:
    s = cls(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    return dict(s.validated_data)


def deegpotten(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "deegpotten": [
            {"id": p.pk, "naam": p.name}
            for p in DoughPool.objects.for_tenant(tenant).order_by("name")[:50]
        ]
    }


def bereid_daglimiet(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(DaglimietParams, params)
    product: Product | None = Product.objects.filter(
        tenant=tenant, pk=data["product_id"], is_archived=False
    ).first()
    if product is None:
        raise ActieFout("Product niet gevonden.", 404)
    root = product.capacity_root
    oud = (
        DailyCapacityOverride.objects.filter(product=root, date=data["datum"], tenant=tenant)
        .values_list("capacity", flat=True)
        .first()
    )
    nieuw = data["limiet"]

    def uitvoer() -> None:
        set_daily_capacity_override(product, data["datum"], nieuw, tenant, None)

    dag = data["datum"].strftime("%d-%m-%Y")
    zin = (
        f"{root.name} op {dag}: daglimiet {'vast' if oud is None else oud} wordt "
        f"{'vast' if nieuw is None else nieuw}"
    )
    return Voorbereid(
        "products.DailyCapacityOverride",
        f"{product.pk}:{data['datum'].isoformat()}",
        {"limiet": oud},
        {"limiet": nieuw},
        uitvoer,
        zin,
    )


def terug_daglimiet(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    product_id, datum = object_id.split(":", 1)
    return {"product_id": int(product_id), "datum": datum, "limiet": voor["limiet"]}


def bereid_deegpot(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(DeegpotParams, params)
    pot: DoughPool | None = (
        DoughPool.objects.for_tenant(tenant).filter(pk=data["deegpot_id"]).first()
    )
    if pot is None:
        raise ActieFout("Deegpot niet gevonden.", 404)
    oud = (
        DoughPoolOverride.objects.for_tenant(tenant)
        .filter(pool=pot, date=data["datum"])
        .values_list("kilos", flat=True)
        .first()
    )
    nieuw = data["kilos"]

    def uitvoer() -> None:
        set_day_kilos(tenant, None, pot, data["datum"], nieuw)

    def tekst(waarde: Decimal | None) -> str:
        return "weekschema" if waarde is None else f"{waarde} kg"

    dag = data["datum"].strftime("%d-%m-%Y")
    return Voorbereid(
        "products.DoughPoolOverride",
        f"{pot.pk}:{data['datum'].isoformat()}",
        {"kilos": None if oud is None else str(Decimal(oud).quantize(Decimal("0.01")))},
        {"kilos": None if nieuw is None else str(nieuw)},
        uitvoer,
        f"Deegpot {pot.name} op {dag}: {tekst(oud)} wordt {tekst(nieuw)}",
    )


def terug_deegpot(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    pot_id, datum = object_id.split(":", 1)
    return {"deegpot_id": int(pot_id), "datum": datum, "kilos": voor["kilos"]}


agent_lezen_beheer.registreer("deegpotten_lezen", Lezer("planning", deegpotten))
agent_actie.registreer(
    "daglimiet_zetten", Handler("planning", Kleur.GROEN, bereid_daglimiet, terug_daglimiet)
)
agent_actie.registreer(
    "deegpot_kilos_zetten", Handler("planning", Kleur.GROEN, bereid_deegpot, terug_deegpot)
)
