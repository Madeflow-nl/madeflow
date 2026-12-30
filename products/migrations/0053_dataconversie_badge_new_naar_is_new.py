"""Dataconversie: badge_type='new' uitfaseren naar is_new_until.

Nu de webshop-badge "Nieuw" via de model-property is_new (op is_new_until) werkt,
is het oude admin-only veld badge_type='new' overbodig. Deze migratie zet bestaande
'new'-rijen om zodat de badge blijft tonen: badge_type wordt 'none' en is_new_until
krijgt vandaag+30 dagen - maar ALLEEN als is_new_until nog leeg is (een al ingestelde
datum wordt niet overschreven). Idempotent en veilig bij nul rijen.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.db import migrations
from django.utils import timezone


def convert_new_badges(product_model: Any, today: date) -> None:
    """Zet badge_type='new' om naar is_new_until (alleen waar null) + badge_type='none'.

    Idempotent: rijen zonder badge_type='new' blijven ongemoeid, en een reeds
    ingestelde is_new_until wordt niet overschreven. Geldt tenant-overstijgend
    (een migratie draait over alle rijen).
    """
    until = today + timedelta(days=30)
    # Eerst is_new_until vullen waar leeg, terwijl badge_type nog 'new' is.
    product_model.objects.filter(badge_type="new", is_new_until__isnull=True).update(
        is_new_until=until
    )
    # Daarna de oude bron neutraliseren voor alle 'new'-rijen.
    product_model.objects.filter(badge_type="new").update(badge_type="none")


def forwards(apps: Any, schema_editor: Any) -> None:
    product_model = apps.get_model("products", "Product")
    convert_new_badges(product_model, timezone.localdate())


class Migration(migrations.Migration):

    dependencies = [
        ("products", "0052_product_category_order"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
