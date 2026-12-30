"""Wie moet TOTP-2FA hebben? (scope voor de enforcement-gate).

Bewust NIET ``core.mixins.has_minimum_role``: die bypasst demo-tenants (geeft
``True``), terwijl de gate demo juist moet uitsluiten. Eén plek, getest, hergebruikt
door de middleware.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from accounts.services.totp import has_confirmed_device
from accounts.services.totp_trust import device_is_trusted
from core.models import TenantStaff, TenantStaffTotpPolicy

if TYPE_CHECKING:
    from django.http import HttpRequest


def requires_totp(request: HttpRequest) -> bool:
    """Of TOTP afgedwongen moet worden voor de huidige gebruiker.

    Volgorde (elke stap een expliciete vroege return):
        1. anoniem / geen user -> False
        2. geen tenant -> False
        3. superuser -> True, ook op een demo-bakkerij en ook als de bakkerij 2FA
           uitzet (de schakelaar is van de bakkerij; een superuser komt in /admin/ en /platform/)
           daarna: demo-tenant -> False (demo wordt voor gewone accounts nooit afgedwongen)
        4. hoofdschakelaar ``tenant.totp_active`` uit -> False (niemand van de
           bakkerij, ook de eigenaar niet; bewuste, gelogde risk-acceptance)
           en anders eigenaar -> True
        5. baker/employee: de per-rol-policy is een **opt-OUT**. Geen rij = de veilige
           default (verplicht), zodat een nieuwe (nog niet via de tab geconfigureerde)
           tenant secure by default is. Een rij met ``required=False`` zet de rol-plicht uit.
        6. wie via de rol niet verplicht is (opted-out baker/employee, of cashier):
           tóch afdwingen als de gebruiker zelf een bevestigd device heeft -- een
           vrijwillige opt-in moet bij login ook echt gevraagd worden.

    Demo, anoniem en buiten-tenant-context vallen vóór stap 5 op False.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return False
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return False  # buiten-tenant-context nooit afdwingen
    if user.is_superuser:
        # Vóór demo en hoofdschakelaar: een platform-superuser doet altijd 2FA, ook als hij
        # op een demo-bakkerij meekijkt (productowner 5 dec 2026: superuser op demo en test).
        return True
    if getattr(tenant, "is_demo", False):
        return False  # demo-tenants: de gedeelde demo-identiteit en rondleidingsaccounts niet
    if not getattr(tenant, "totp_active", False):
        return False  # hoofdschakelaar uit: niemand in de tenant, ook de eigenaar niet
    staff = TenantStaff.objects.filter(user=user, tenant=tenant, is_active=True).first()
    if staff is None:
        return False
    if staff.role == TenantStaff.ROLE_OWNER:
        return True  # eigenaar aan zolang de hoofdschakelaar aan staat
    if staff.role in (TenantStaff.ROLE_BAKER, TenantStaff.ROLE_EMPLOYEE):
        policy = TenantStaffTotpPolicy.objects.for_tenant(tenant).filter(role=staff.role).first()
        if policy is None or policy.required:
            return True  # secure by default: geen rij = verplicht
    # Opted-out rol of cashier: respecteer een vrijwillig opgezet device (opt-in).
    return has_confirmed_device(user)


def kassa_password_session_needs_totp(request: HttpRequest) -> bool:
    """Of een niet-pincode-sessie op de kassa-host eerst de tweede factor moet halen.

    ISO-2: een wachtwoordlogin op de kassa-host gaat door dezelfde TOTP-eis als op de
    backoffice. Alleen voor wie al een bevestigd device heeft: de kassa-host heeft
    geen inschrijfpagina (inschrijven gebeurt op de backoffice), en zonder device is
    er nog geen tweede factor om te omzeilen. Een TOTP-vertrouwd apparaat (cookie)
    slaat de stap over, net als in de gate.
    """
    if not requires_totp(request) or not has_confirmed_device(request.user):  # type: ignore[arg-type]
        return False
    is_verified = getattr(request.user, "is_verified", None)
    if callable(is_verified) and is_verified():
        return False
    return not device_is_trusted(request, request.user)  # type: ignore[arg-type]
