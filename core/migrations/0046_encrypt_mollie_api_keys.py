"""Data migration: encrypt existing plaintext mollie_api_key values."""

from django.db import migrations


def encrypt_forward(apps, schema_editor):
    """Encrypt all plaintext mollie_api_key values using EncryptedCharField."""
    Tenant = apps.get_model("core", "Tenant")
    # Import here so the migration can run in any settings context.
    from core.model_fields import _ENC_PREFIX, EncryptedCharField

    field = EncryptedCharField()

    for tenant in Tenant.objects.exclude(mollie_api_key="").iterator():
        # Skip already encrypted values
        if tenant.mollie_api_key.startswith(_ENC_PREFIX):
            continue
        encrypted = field.get_prep_value(tenant.mollie_api_key)
        Tenant.objects.filter(pk=tenant.pk).update(mollie_api_key=encrypted)


def decrypt_reverse(apps, schema_editor):
    """Decrypt all encrypted mollie_api_key values back to plaintext."""
    Tenant = apps.get_model("core", "Tenant")
    from core.model_fields import _ENC_PREFIX, _get_fernet

    f = _get_fernet()

    for tenant in Tenant.objects.exclude(mollie_api_key="").iterator():
        if not tenant.mollie_api_key.startswith(_ENC_PREFIX):
            continue
        token = tenant.mollie_api_key[len(_ENC_PREFIX) :]
        plaintext = f.decrypt(token.encode()).decode()
        Tenant.objects.filter(pk=tenant.pk).update(mollie_api_key=plaintext)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0045_accounting_export_format"),
    ]

    operations = [
        migrations.RunPython(encrypt_forward, decrypt_reverse),
    ]
