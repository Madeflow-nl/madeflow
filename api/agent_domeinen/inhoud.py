"""Domein website-inhoud van de brede agent-sleutel (ADR-0019, COMMIT_12b, besluit 10).

Pagina's en FAQ. Wijzigen is oranje-plus: de tekst staat direct live, dus het is altijd eerst een
voorstel met de nieuwe tekst. Dezelfde schrijvers als het scherm: ``werk_pagina_bij`` voor een
pagina, ``FaqItemSerializer`` (gedeeltelijk) voor een FAQ-item. Beide zijn terug te zetten.
Niet: pagina's of FAQ-items aanmaken, verwijderen of herordenen.
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from api.services.agent_lezen_beheer import LeesFout, Lezer
from core.models import Tenant
from pages.models import Page
from pages.services_bijwerken import PaginaFout, huidige_velden, werk_pagina_bij
from shop.models import FaqItem
from shop.serializers import FaqItemSerializer

PAGINA_VELDEN = ("title", "content", "meta_description")
FAQ_VELDEN = ("question", "answer", "is_active")


class PaginaParams(serializers.Serializer):  # type: ignore[misc]
    pagina_id = serializers.IntegerField(min_value=1)
    title = serializers.CharField(required=False, max_length=200)
    content = serializers.CharField(required=False, allow_blank=True, max_length=50000)
    meta_description = serializers.CharField(required=False, allow_blank=True, max_length=300)


class FaqParams(serializers.Serializer):  # type: ignore[misc]
    faq_id = serializers.IntegerField(min_value=1)
    question = serializers.CharField(required=False, max_length=300)
    answer = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


def _geldig(
    cls: type[serializers.Serializer], params: dict[str, Any], velden: tuple[str, ...]
) -> dict[str, Any]:
    s = cls(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    data = dict(s.validated_data)
    if not any(k in data for k in velden):
        raise ActieFout("Geef minstens één veld om te wijzigen.", 400)
    return data


# --- lezen ---


def paginas(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    pagina_id = params.get("pagina_id")
    if pagina_id:
        page = Page.objects.filter(tenant=tenant, pk=pagina_id).first()
        if page is None:
            raise LeesFout("Pagina niet gevonden.", 404)
        return {"id": page.pk, "systeem": page.is_system, **huidige_velden(page)}
    return {
        "paginas": [
            {"id": p.pk, "titel": p.title, "slug": p.slug, "systeem": p.is_system}
            for p in Page.objects.filter(tenant=tenant).order_by("nav_order")[:50]
        ]
    }


def faq(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "faq": [
            {"id": f.pk, "vraag": f.question, "antwoord": f.answer, "actief": f.is_active}
            for f in FaqItem.tenant_objects.for_tenant(tenant).order_by("sort_order")[:100]
        ]
    }


# --- schrijven ---


def bereid_pagina(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(PaginaParams, params, PAGINA_VELDEN)
    page = Page.objects.filter(tenant=tenant, pk=data["pagina_id"]).first()
    if page is None:
        raise ActieFout("Pagina niet gevonden.", 404)
    if page.is_system and "content" in data:
        raise ActieFout("De inhoud van een systeempagina wordt automatisch gevuld.", 400)
    nu = huidige_velden(page)
    wijzig = {k: data[k] for k in PAGINA_VELDEN if k in data}
    voor = {k: nu[k] for k in wijzig}

    def uitvoer() -> None:
        try:
            werk_pagina_bij(tenant, page.pk, {**huidige_velden(page), **wijzig}, actor=None)
        except PaginaFout as exc:
            raise ActieFout(str(exc), 409) from exc

    velden = ", ".join(
        {"title": "titel", "content": "tekst", "meta_description": "omschrijving"}[k]
        for k in wijzig
    )
    return Voorbereid(
        "pages.Page",
        str(page.pk),
        voor,
        wijzig,
        uitvoer,
        f"Pagina {page.title}: {velden} aangepast",
    )


def terug_pagina(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    return {"pagina_id": int(object_id), **voor}


def bereid_faq(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(FaqParams, params, FAQ_VELDEN)
    item = FaqItem.tenant_objects.for_tenant(tenant).filter(pk=data["faq_id"]).first()
    if item is None:
        raise ActieFout("FAQ-vraag niet gevonden.", 404)
    wijzig = {k: data[k] for k in FAQ_VELDEN if k in data}
    voor = {k: getattr(item, k) for k in wijzig}

    def uitvoer() -> None:
        s = FaqItemSerializer(item, data=wijzig, partial=True)
        if not s.is_valid():
            raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
        s.save()

    return Voorbereid(
        "shop.FaqItem", str(item.pk), voor, wijzig, uitvoer, f"FAQ '{item.question[:60]}' aangepast"
    )


def terug_faq(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    return {"faq_id": int(object_id), **voor}


agent_lezen_beheer.registreer("paginas_lezen", Lezer("inhoud", paginas))
agent_lezen_beheer.registreer("faq_lezen", Lezer("inhoud", faq))
agent_actie.registreer(
    "pagina_wijzigen", Handler("inhoud", Kleur.ORANJE_PLUS, bereid_pagina, terug_pagina)
)
agent_actie.registreer("faq_wijzigen", Handler("inhoud", Kleur.ORANJE_PLUS, bereid_faq, terug_faq))
