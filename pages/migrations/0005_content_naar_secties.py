"""Zet de vrije HTML van bestaande pagina's om in een eerste tekstblok.

Bestaande bakkerijen hebben al pagina's met tekst in ``Page.content``. Die tekst is
van hen en mag niet verdwijnen doordat wij het model veranderen. Elke pagina met
inhoud krijgt daarom één blok van het type "tekst" met precies die inhoud.

``Page.content`` blijft staan en wordt niet leeggemaakt: zolang beide paden naast
elkaar bestaan is dat het vangnet, en een migratie die tekst weggooit is niet
terug te draaien.
"""

from __future__ import annotations

from django.db import migrations


def content_naar_secties(apps, schema_editor):
    """Elke pagina met inhoud krijgt een tekstblok met die inhoud."""
    Page = apps.get_model("pages", "Page")
    PageSection = apps.get_model("pages", "PageSection")

    for page in Page.objects.exclude(content="").exclude(content=None).iterator():
        # Al omgezet (bijvoorbeeld bij een herhaalde run): niets doen.
        if PageSection.objects.filter(page=page).exists():
            continue
        PageSection.objects.create(
            tenant_id=page.tenant_id,
            page=page,
            section_type="tekst",
            order=0,
            body=page.content,
            is_active=True,
        )


def secties_terug(apps, schema_editor):
    """Draai de omzetting terug: de tekstblokken die deze migratie maakte.

    Page.content is nooit aangeraakt, dus terugdraaien kost geen inhoud.
    """
    PageSection = apps.get_model("pages", "PageSection")
    PageSection.objects.filter(section_type="tekst", order=0).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("pages", "0004_pagesection"),
    ]

    operations = [
        migrations.RunPython(content_naar_secties, secties_terug),
    ]
