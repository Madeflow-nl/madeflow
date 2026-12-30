"""Versleutel de bestaande platte TOTP-sleutels (``FIELD_ENCRYPTION_KEY``, Fernet).

Idempotent: waarden die al met ``enc::`` beginnen blijven staan. Terugdraaien zet de
platte hex terug, zodat een rollback van de code (zonder het veld) weer werkt.
"""

from typing import Any

from django.db import migrations

from core.model_fields import _ENC_PREFIX, _get_fernet


def versleutel(apps: Any, schema_editor: Any) -> None:
    device = apps.get_model("otp_totp", "TOTPDevice")
    f = _get_fernet()
    for pk, key in device.objects.values_list("pk", "key"):
        if not key or key.startswith(_ENC_PREFIX):
            continue
        device.objects.filter(pk=pk).update(key=_ENC_PREFIX + f.encrypt(key.encode()).decode())


def ontsleutel(apps: Any, schema_editor: Any) -> None:
    device = apps.get_model("otp_totp", "TOTPDevice")
    f = _get_fernet()
    for pk, key in device.objects.values_list("pk", "key"):
        if key and key.startswith(_ENC_PREFIX):
            device.objects.filter(pk=pk).update(
                key=f.decrypt(key[len(_ENC_PREFIX) :].encode()).decode()
            )


class Migration(migrations.Migration):
    dependencies = [
        ("otp_totp", "0004_key_breder"),
    ]

    operations = [migrations.RunPython(versleutel, ontsleutel)]
