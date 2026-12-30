"""Kenmerk zonder_betaalweg_bedoeld op bestaande nul-afspraken (koude blik 3, keuze 1a).

Logica in ``recurring_orders/_backfill_zonder_betaalweg.py``. Terugdraaien laat het
veld staan (noop): het veld zelf verdwijnt bij het terugdraaien van 0020.
"""

from __future__ import annotations

from typing import Any

from django.db import migrations


def _forward(apps: Any, schema_editor: Any) -> None:
    from recurring_orders._backfill_zonder_betaalweg import run

    run(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("recurring_orders", "0020_schedule_zonder_betaalweg_bedoeld"),
        ("accounts", "0019_customeraccount_session_generation"),
    ]

    operations = [
        migrations.RunPython(_forward, migrations.RunPython.noop),
    ]
