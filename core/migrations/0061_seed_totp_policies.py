from __future__ import annotations

from django.db import migrations


def seed_totp_policies(apps, schema_editor):
    """Zet secure-by-default 2FA aan voor alle bestaande non-demo tenants.

    Per non-demo tenant: ``totp_active=True`` plus een verplicht-policy-rij voor
    ``baker`` en ``employee``. Demo-tenants blijven ongemoeid (worden sowieso door
    ``requires_totp`` uitgesloten). Idempotent via ``get_or_create``; geeft het
    aantal nieuw geseede tenants terug zodat de test idempotentie kan bewijzen.

    LET OP go-live: dit zet bestaande staff bij hun volgende login op
    2FA-enrollment. Zie de Tripwire in PLAN_ROLLEN_2FA_FASE1.md.
    """
    Tenant = apps.get_model("core", "Tenant")
    TenantStaffTotpPolicy = apps.get_model("core", "TenantStaffTotpPolicy")

    seeded = 0
    for tenant in Tenant.objects.filter(is_demo=False):
        if not tenant.totp_active:
            tenant.totp_active = True
            tenant.save(update_fields=["totp_active"])
        created_any = False
        for role in ("baker", "employee"):
            _, created = TenantStaffTotpPolicy.objects.get_or_create(
                tenant=tenant,
                role=role,
                defaults={"required": True},
            )
            created_any = created_any or created
        if created_any:
            seeded += 1
    return seeded


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0060_totp_master_and_policy"),
    ]

    operations = [
        # reverse = noop: secure-by-default is niet zinvol terug te draaien
        # (zou bescherming weghalen); de schema-migratie blijft wel reversibel.
        migrations.RunPython(seed_totp_policies, migrations.RunPython.noop),
    ]
