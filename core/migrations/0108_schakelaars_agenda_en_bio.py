"""Schakelaars voor de website-agenda en de biologische administratie.

Nieuwe bakkerijen starten met beide uit. Een bakkerij die het onderdeel al gebruikt
krijgt de schakelaar aan, zodat bij deze migratie niets verdwijnt: de agenda bij een
agenda-item of een agenda-blok op een pagina; de biologische administratie bij een
bio-certificaat, een bevroren massabalans, een biologisch ingrediënt of een levering
(Trace en de massabalans werken op elke ingevoerde levering).
"""

from __future__ import annotations

from typing import Any

from django.db import migrations, models


def zet_aan_bij_gebruik(apps: Any, schema_editor: Any) -> None:
    Tenant = apps.get_model("core", "Tenant")
    AgendaItem = apps.get_model("website_agenda", "AgendaItem")
    BioCertificaat = apps.get_model("sourcing", "BioCertificaat")
    MassabalansArchief = apps.get_model("sourcing", "MassabalansArchief")
    Ingredient = apps.get_model("recipes", "Ingredient")
    PageSection = apps.get_model("pages", "PageSection")
    Levering = apps.get_model("sourcing", "Levering")
    for bron in (
        AgendaItem.objects.values("tenant_id"),
        PageSection.objects.filter(section_type="agenda").values("tenant_id"),
    ):
        Tenant.objects.filter(pk__in=bron).update(website_agenda_enabled=True)
    for bron in (
        Levering.objects.values("tenant_id"),
        BioCertificaat.objects.values("tenant_id"),
        MassabalansArchief.objects.values("tenant_id"),
        Ingredient.objects.filter(is_organic=True).values("tenant_id"),
    ):
        Tenant.objects.filter(pk__in=bron).update(organic_admin_enabled=True)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0107_lokale_apparaten_schakelaars"),
        ("website_agenda", "0002_action_url_charfield"),
        ("pages", "0011_page_translation"),
        ("sourcing", "0022_supplier_openbare_naam"),
        ("recipes", "0036_ingredient_telt_in_massabalans_als"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="website_agenda_enabled",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Agenda voor een eigen website: de tab Agenda (website) in Instellingen en de "
                    "openbare feed /api/website/agenda/. Uit = de tab is weg en de feed bestaat "
                    "niet voor deze bakkerij. Zie docs/features/optionele-onderdelen.md."
                ),
            ),
        ),
        migrations.AddField(
            model_name="tenant",
            name="organic_admin_enabled",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Administratie voor een biologisch gecertificeerde bakkerij: massabalans, "
                    "trace en bio-certificaten. Uit = die pagina's bestaan niet voor deze "
                    "bakkerij; inkoop en leveringen blijven werken. "
                    "Zie docs/features/optionele-onderdelen.md."
                ),
            ),
        ),
        migrations.RunPython(zet_aan_bij_gebruik, migrations.RunPython.noop),
    ]
