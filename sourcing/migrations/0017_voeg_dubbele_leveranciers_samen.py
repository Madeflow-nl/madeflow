"""Voeg per tenant de leveranciers samen die alleen in hoofdletters verschillen.

"GROOTHANDEL" en "Groothandel" zijn door de exacte naam-match twee rijen geworden, elk met een
eigen alias-geheugen. Daardoor kende de ene stapel Rietsuiker niet
terwijl de andere hem wel kende. De oudste rij blijft en wordt de leverancier; leveringen,
facturen en aliassen hangen ernaartoe, de dubbelen worden gedeactiveerd.

Niets wordt verwijderd (een leverancier is bewijsmateriaal voor een SKAL-controle), met één
uitzondering: een alias die na het omhangen dubbel zou staan. Een alias is afgeleide,
opnieuw leerbare data, en de unique-constraint (supplier, ruwe_naam_norm) staat geen kopie
toe; de meest recent bijgewerkte alias wint.

De functie staat los van de migratie-klasse zodat een test hem direct kan aanroepen.
"""

from __future__ import annotations

from typing import Any

from django.db import migrations


def _sleutel(naam: str) -> str:
    return (naam or "").strip().lower()


def _hang_aliassen_om(alias_model: Any, blijver: Any, dubbel: Any) -> int:
    """Verhuis de aliassen van een dubbel naar de blijver; bij een botsing wint de nieuwste."""
    verwijderd = 0
    for alias in alias_model.objects.filter(supplier=dubbel):
        bestaand = alias_model.objects.filter(
            supplier=blijver, ruwe_naam_norm=alias.ruwe_naam_norm
        ).first()
        if bestaand is None:
            alias.supplier = blijver
            alias.save(update_fields=["supplier"])
            continue
        if alias.updated_at > bestaand.updated_at:
            bestaand.delete()
            alias.supplier = blijver
            alias.save(update_fields=["supplier"])
        else:
            alias.delete()
        verwijderd += 1
    return verwijderd


def voeg_dubbele_leveranciers_samen(apps: Any, schema_editor: Any = None) -> list[str]:
    """Voeg de dubbelen samen en geef per samenvoeging een logregel terug."""
    Supplier = apps.get_model("sourcing", "Supplier")
    Levering = apps.get_model("sourcing", "Levering")
    Inkoopfactuur = apps.get_model("sourcing", "Inkoopfactuur")
    Alias = apps.get_model("sourcing", "SupplierIngredientAlias")

    regels: list[str] = []
    groepen: dict[tuple[int, str], list[Any]] = {}
    # Alleen actieve rijen groeperen: een gedeactiveerde dubbel is al samengevoegd. Daardoor
    # is deze functie idempotent en levert een tweede run geen logregels meer op.
    for supplier in Supplier.objects.filter(is_active=True).order_by("created_at", "pk"):
        groepen.setdefault((supplier.tenant_id, _sleutel(supplier.name)), []).append(supplier)

    for (tenant_id, sleutel), suppliers in groepen.items():
        if len(suppliers) < 2:
            continue
        blijver, *dubbelen = suppliers
        for dubbel in dubbelen:
            leveringen = Levering.objects.filter(supplier=dubbel).update(supplier=blijver)
            facturen = Inkoopfactuur.objects.filter(supplier=dubbel).update(supplier=blijver)
            verwijderde_aliassen = _hang_aliassen_om(Alias, blijver, dubbel)
            dubbel.is_active = False
            dubbel.save(update_fields=["is_active"])
            regels.append(
                f"tenant {tenant_id}: '{dubbel.name}' (#{dubbel.pk}) -> "
                f"'{blijver.name}' (#{blijver.pk}); {leveringen} leveringen, "
                f"{facturen} facturen, {verwijderde_aliassen} alias-botsingen opgelost "
                f"[sleutel {sleutel}]"
            )
    return regels


def _vooruit(apps: Any, schema_editor: Any) -> None:
    for regel in voeg_dubbele_leveranciers_samen(apps, schema_editor):
        print(regel)


def _terug(apps: Any, schema_editor: Any) -> None:
    """Onomkeerbaar in de zin dat splitsen geen informatie teruggeeft; expres een no-op.

    Terugdraaien mag de migratie niet laten klappen, maar de dubbelen opnieuw uit elkaar
    trekken zou gokken zijn: welke levering hing aan welke spelling is niet meer bekend.
    """


class Migration(migrations.Migration):
    dependencies = [
        ("sourcing", "0016_levering_controle_groen_levering_controle_rood_and_more"),
    ]

    operations = [migrations.RunPython(_vooruit, _terug)]
