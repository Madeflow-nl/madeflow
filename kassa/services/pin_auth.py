"""Pincode-auth service voor de kassa.

`set_pin` zet een 6-cijferige pincode op een TenantStaff: gehasht via Django's
`make_password` (PBKDF2), uniek binnen de bakkerij. De uniek-per-tenant-regel
leeft in `pin_collision` zodat zowel de buitendeur (`PinSetForm`) als de service
exact dezelfde bron gebruiken (ADR-0002: business rule in twee lagen, één
waarheid). De service is de fail-closed vangnet voor callers die de form
overslaan.

Pincode-verificatie/unlock + de lockout-teller-logica komen in COMMIT_4; de
velden (`failed_pin_attempts`, `pin_locked_until`) worden hier al gereset bij
het (her)instellen van een pincode.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import TenantStaff
from core.services.activity_log import log_activity
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, get_active_device

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.db.models import QuerySet
    from django.http import HttpRequest

    from core.models import Tenant

PIN_IN_USE_MESSAGE = "Deze pincode is al in gebruik binnen je bakkerij. Kies een andere."

# Pincode-lockout per apparaat: na zoveel foute pogingen valt pin-login weg en
# moet de medewerker met het volledige wachtwoord opnieuw inloggen.
PIN_LOCKOUT_THRESHOLD = 5
PIN_LOCKOUT_DURATION = timedelta(minutes=15)

# Rem per bakkerij, bovenop die per apparaat: wie steeds een nieuw apparaat laat
# vertrouwen begint per apparaat weer bij nul, maar niet per bakkerij. Vast
# venster vanaf de eerste fout; een geslaagde ontgrendeling reset hem niet,
# anders kan een rader tussen de echte medewerkers door blijven proberen.
TENANT_PIN_FAIL_THRESHOLD = 20
TENANT_PIN_FAIL_WINDOW = timedelta(minutes=15)

# Rem op pincode-instellen: de uniek-per-tenant-check verraadt of een kandidaat
# de pincode van een collega is, dus elke ingediende kandidaat telt (ook een
# mismatch), per medewerker en per bakkerij, over sessies heen.
PIN_SET_STAFF_THRESHOLD = 5
PIN_SET_TENANT_THRESHOLD = 20
PIN_SET_WINDOW = timedelta(hours=1)


def _tenant_fail_key(tenant: Tenant) -> str:
    return f"kassa_pin_fail:{tenant.pk}"


def tenant_pin_locked(tenant: Tenant) -> bool:
    """True zolang de rem per bakkerij actief is (het lock-scherm toont dan het slot)."""
    count: int = cache.get(_tenant_fail_key(tenant), 0)
    return count >= TENANT_PIN_FAIL_THRESHOLD


def _count_in_window(key: str, window: timedelta) -> int:
    """Hoog de teller *key* op in een vast venster vanaf de eerste telling."""
    timeout = int(window.total_seconds())
    if cache.add(key, 1, timeout=timeout):
        return 1
    try:
        count: int = cache.incr(key)
    except ValueError:  # net verlopen tussen add en incr
        cache.add(key, 1, timeout=timeout)
        return 1
    return count


def _register_tenant_pin_failure(tenant: Tenant, request: HttpRequest) -> None:
    count = _count_in_window(_tenant_fail_key(tenant), TENANT_PIN_FAIL_WINDOW)
    if count == TENANT_PIN_FAIL_THRESHOLD:
        log_activity(
            tenant=tenant,
            actor=None,
            action="kassa_pin_tenant_locked",
            target_type="tenant",
            target_id=tenant.pk,
            target_label=tenant.name,
            request=request,
        )


def register_pin_set_attempt(staff: TenantStaff, request: HttpRequest) -> bool:
    """Tel een pincode-instelpoging van *staff*; False als de rem dicht zit.

    Wordt aangeroepen voor elke ingediende kandidaat, vóór de uniek-check, zodat
    het afgrazen van de pincoderuimte via de botsingsmelding onhaalbaar is.
    """
    staff_count = _count_in_window(f"kassa_pin_set:staff:{staff.pk}", PIN_SET_WINDOW)
    tenant_count = _count_in_window(f"kassa_pin_set:tenant:{staff.tenant_id}", PIN_SET_WINDOW)
    if staff_count == PIN_SET_STAFF_THRESHOLD + 1 or tenant_count == PIN_SET_TENANT_THRESHOLD + 1:
        log_activity(
            tenant=staff.tenant,
            actor=staff.user,
            action="kassa_pin_set_limited",
            target_type="tenant_staff",
            target_id=staff.pk,
            target_label=staff.user.get_username(),
            request=request,
        )
    return staff_count <= PIN_SET_STAFF_THRESHOLD and tenant_count <= PIN_SET_TENANT_THRESHOLD


def pin_collision(tenant: Tenant, raw_pin: str, exclude_staff_pk: int | None = None) -> bool:
    """True als *raw_pin* al door een andere staff binnen *tenant* gebruikt wordt.

    Een gesalte hash is niet uniek-indexeerbaar, dus we vergelijken met
    `check_password` over de staff die een pincode hebben. O(aantal-staff)
    hash-verificaties; bij een bakkerij met enkele medewerkers verwaarloosbaar.
    """
    qs = TenantStaff.objects.filter(tenant=tenant).exclude(pin_hash="")
    if exclude_staff_pk is not None:
        qs = qs.exclude(pk=exclude_staff_pk)
    return any(check_password(raw_pin, staff.pin_hash) for staff in qs)


def set_pin(
    staff: TenantStaff,
    raw_pin: str,
    actor: User | None = None,
    request: HttpRequest | None = None,
) -> TenantStaff:
    """Zet (of wijzig) de pincode van *staff*. Fail-closed bij botsing.

    Format-validatie (precies 6 cijfers) hoort aan de buitendeur (`PinSetForm`);
    deze service bewaakt de business-regel uniek-per-tenant en de mutatie.
    """
    if pin_collision(staff.tenant, raw_pin, exclude_staff_pk=staff.pk):
        raise ValidationError(PIN_IN_USE_MESSAGE)

    staff.pin_hash = make_password(raw_pin)
    staff.login_type = "pin"
    staff.failed_pin_attempts = 0
    staff.pin_locked_until = None
    staff.save(
        update_fields=[
            "pin_hash",
            "login_type",
            "failed_pin_attempts",
            "pin_locked_until",
            "updated_at",
        ]
    )

    log_activity(
        tenant=staff.tenant,
        actor=actor or staff.user,
        action="kassa_pin_set",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_username(),
        request=request,
    )
    return staff


def reset_pin(
    staff: TenantStaff,
    actor: User | None = None,
    request: HttpRequest | None = None,
) -> TenantStaff:
    """Wis de pincode van *staff* (eigenaar-noodknop): terug naar wachtwoord-login.

    Idempotent: zonder pincode verandert er feitelijk niets. Reset ook de
    lockout-velden zodat een nieuwe pincode schoon begint.
    """
    staff.pin_hash = ""
    staff.login_type = "password"
    staff.failed_pin_attempts = 0
    staff.pin_locked_until = None
    staff.save(
        update_fields=[
            "pin_hash",
            "login_type",
            "failed_pin_attempts",
            "pin_locked_until",
            "updated_at",
        ]
    )
    log_activity(
        tenant=staff.tenant,
        actor=actor,
        action="kassa_pin_reset",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_username(),
        request=request,
    )
    return staff


def _met_pin(tenant: Tenant) -> QuerySet[TenantStaff]:
    """Actieve medewerkers van *tenant* met een pincode (een oud-medewerker valt weg)."""
    return (
        TenantStaff.objects.filter(tenant=tenant, is_active=True, user__is_active=True)
        .exclude(pin_hash="")
        .select_related("user")
    )


def wie_tegels(tenant: Tenant) -> list[dict[str, object]]:
    """De tegels voor "Wie ben je?" (PLAN_KEUZELIJSTEN K5b): alleen medewerkers met pincode.

    Leeg bij hooguit één medewerker: dan valt er niets te kiezen en blijft het gewone pinpad.
    Dubbele voornamen krijgen de eerste letter van de achternaam erbij.
    """
    staff = list(_met_pin(tenant).order_by("user__first_name", "user__username"))
    if len(staff) < 2:
        return []
    voornamen = [s.user.first_name.strip() or s.user.get_username() for s in staff]
    tegels: list[dict[str, object]] = []
    for s, voornaam in zip(staff, voornamen, strict=True):
        achter = s.user.last_name.strip()
        naam = f"{voornaam} {achter[:1]}." if achter and voornamen.count(voornaam) > 1 else voornaam
        initialen = (voornaam[:1] + (achter[:1] or voornaam[1:2])).upper()
        # Rol op de tegel zoals de demo (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_14); de template vertaalt.
        tegels.append(
            {"id": s.pk, "naam": naam, "initialen": initialen, "rol": s.get_role_display()}
        )
    return tegels


def _resolve_staff_by_pin(
    tenant: Tenant, raw_pin: str, staff_id: int | None = None
) -> TenantStaff | None:
    """Vind de staff binnen *tenant* wiens pincode-hash op *raw_pin* matcht.

    De pincode is uniek-per-tenant (COMMIT_3), dus er matcht hooguit één staff.
    Met *staff_id* ("Wie ben je?") telt alleen die medewerker; een id van een andere
    zaak of zonder pincode vindt niemand. O(aantal-staff-met-pin) `check_password`-
    verificaties; bij enkele medewerkers verwaarloosbaar.
    """
    kandidaten = _met_pin(tenant)
    if staff_id is not None:
        kandidaten = kandidaten.filter(pk=staff_id)
    for staff in kandidaten:
        candidate: TenantStaff = staff
        if check_password(raw_pin, candidate.pin_hash):
            return candidate
    return None


def verify_pin(
    request: HttpRequest, tenant: Tenant, raw_pin: str, staff_id: int | None = None
) -> User | None:
    """Resolve de medewerker achter *raw_pin* op een vertrouwd apparaat.

    Fail-closed in lagen: (1) device-gate - alleen op een vertrouwd, niet-
    ingetrokken apparaat (token uit de cookie); (2) lockout - na te veel foute
    pogingen op dit toestel valt pin-login weg tot de cooldown voorbij is;
    (3) rem per bakkerij over alle apparaten; (4) staff-resolutie via de
    uniek-per-tenant pincode, alleen actieve medewerkers. Geeft de `User` terug
    bij succes (de view doet `login()` voor de attributie), anders None.

    De lockout-teller leeft op het APPARAAT (`KassaTrustedDevice`), niet op de
    medewerker: op een gedeelde tablet hoort een foute pincode bij niemand.
    """
    # bewust lineair: vier volgtijdelijke poorten (device -> lockout -> tenantrem -> match),
    # elke met een eigen vroege uitgang; opsplitsen zou de fail-closed-volgorde
    # juist minder leesbaar maken.
    token = request.COOKIES.get(DEVICE_TOKEN_COOKIE, "")
    device = get_active_device(tenant, token)
    if device is None:
        return None  # device-gate: onbekend/ingetrokken apparaat

    now = timezone.now()
    if device.unlock_locked_until is not None:
        if device.unlock_locked_until > now:
            return None  # nog in de lockout-cooldown
        # cooldown voorbij: schone lei
        device.failed_unlock_attempts = 0
        device.unlock_locked_until = None

    if tenant_pin_locked(tenant):
        return None  # rem per bakkerij: te veel foute pincodes over alle apparaten

    staff = _resolve_staff_by_pin(tenant, raw_pin, staff_id)
    if staff is None:
        _register_tenant_pin_failure(tenant, request)
        device.failed_unlock_attempts += 1
        if device.failed_unlock_attempts >= PIN_LOCKOUT_THRESHOLD:
            device.unlock_locked_until = now + PIN_LOCKOUT_DURATION
            log_activity(
                tenant=tenant,
                actor=None,
                action="kassa_pin_device_locked",
                target_type="kassa_trusted_device",
                target_id=device.pk,
                target_label=device.label or "apparaat",
                request=request,
            )
        device.save(update_fields=["failed_unlock_attempts", "unlock_locked_until"])
        return None

    device.failed_unlock_attempts = 0
    device.unlock_locked_until = None
    device.last_seen_at = now
    device.save(update_fields=["failed_unlock_attempts", "unlock_locked_until", "last_seen_at"])
    return staff.user
