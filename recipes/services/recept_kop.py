"""De kop van het receptscherm: wat de bakker naast de getallen wijzigt (plan oude invoer weg, O1).

Naam, categorie, bereiding, voorraad en uitgang rekenen niet; het scherm stuurt ze naast de lijst
getypte wijzigingen (``recept_getypt``) in plaats van via de oude invoer. Alleen wat in de kop
staat verandert; een kop gelijk aan het recept schrijft niets (G8).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe


def _stappen(recept: Recipe) -> list[tuple[str, int | None, int | None]]:
    return [
        (s.instruction, s.duration_minutes, s.temperature)
        for s in recept.preparation_steps.order_by("display_order", "pk")
    ]


def _gewenste_stappen(bereiding: list[dict[str, Any]]) -> list[tuple[str, int | None, int | None]]:
    return [
        (str(s.get("instruction") or "").strip(), s.get("duration_minutes"), s.get("temperature"))
        for s in bereiding
        if str(s.get("instruction") or "").strip()
    ]


def zet_kop(recept: Recipe, tenant: Tenant, kop: dict[str, Any]) -> bool:
    """Zet de kop op *recept* (binnen de transactie van de aanroeper); True als er iets veranderde.

    Raises:
        ValidationError: de naam is al in gebruik, of de categorie hoort niet bij deze bakkerij.
    """
    # audit: geen gebruikersactie - de aanroeper (recept_getypt.sla_getypt_op) logt de opslag
    from recipes.constants import Uitgang, VoorraadEenheid
    from recipes.models import RecipeCategory
    from recipes.services.recipe_create import controleer_naam_vrij, save_preparation_steps

    velden: list[str] = []
    naam = kop.get("naam")
    if naam is not None and naam != recept.name:
        controleer_naam_vrij(tenant, naam, behalve_pk=recept.pk)
        recept.name = naam
        velden.append("name")
    if "categorie" in kop and kop["categorie"] != recept.category_id:
        if kop["categorie"] is None:
            recept.category = None
        else:
            categorie = RecipeCategory.objects.filter(pk=kop["categorie"], tenant=tenant).first()
            if categorie is None:
                raise ValidationError(_("Ongeldige invoer."))
            recept.category = categorie
        velden.append("category")
    for veld in ("houd_voorraad", "uitgang"):
        if veld in kop and kop[veld] != getattr(recept, veld):
            setattr(recept, veld, kop[veld])
            velden.append(veld)
    if "uitgang" in velden:
        # Verbruik telt in gram, verkoop in stuks (zoals de productie-serializer het afleidt).
        recept.voorraad_eenheid = (
            VoorraadEenheid.GRAM if recept.uitgang == Uitgang.VERBRUIK else VoorraadEenheid.STUKS
        )
        velden.append("voorraad_eenheid")
    stappen = "bereiding" in kop and _gewenste_stappen(kop["bereiding"]) != _stappen(recept)
    if stappen:
        save_preparation_steps(recept, kop["bereiding"])
    if velden:
        if {"houd_voorraad", "uitgang"} & set(velden):
            recept.clean()
        recept.save(update_fields=[*velden, "updated_at"])
    elif stappen:
        recept.save(update_fields=["updated_at"])
    return bool(velden) or stappen
