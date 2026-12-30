"""Gedeelde, UI-loze laag voor het instellen van een voornaam.

`set_voornaam` is fail-closed: het weigert een voornaam die een ANDERE actieve
medewerker in dezelfde tenant al heeft, ook bij directe aanroep buiten de
form-buitendeur om (ADR-0002 regel 2 - business rule in twee lagen).

`find_active_staff_by_voornaam` is de gedeelde resolver die zowel de
uniciteit-check (deze commit) als de voornaam-login-backend (COMMIT_5) voedt:
één bron van waarheid, strikt tenant-gescoped. Hij geeft None bij 0 én bij
meerdere matches, zodat een ambigue voornaam nooit op een willekeurige persoon
resolvet (veilige login-default).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models import TenantStaff
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant


class VoornaamAlInGebruik(ValueError):
    """Een andere actieve medewerker in deze tenant heeft deze voornaam al.

    Fail-closed signal: de service weigert de save, ook als de form-buitendeur
    (`VoornaamForm`) is overgeslagen.
    """


def find_active_staff_by_voornaam(tenant: Tenant, voornaam: str) -> TenantStaff | None:
    """Resolve een voornaam naar precies één actieve medewerker, of None.

    Strikt tenant-gescoped (`for_tenant`), case-insensitive en getrimd. Geeft
    None bij 0 én bij meerdere matches: een ambigue voornaam mag nooit op een
    willekeurige persoon resolven. LIMIT 2 = één query die "precies 1" van
    "meerdere" onderscheidt zonder de hele set te laden.
    """
    queryset = TenantStaff.objects.for_tenant(tenant).filter(
        is_active=True,
        user__first_name__iexact=voornaam.strip(),
    )
    matches: list[TenantStaff] = list(queryset[:2])
    if len(matches) == 1:
        return matches[0]
    return None


def set_voornaam(user: User, tenant: Tenant, voornaam: str) -> None:
    """Zet de voornaam (`User.first_name`) van een medewerker, uniek per tenant.

    Fail-closed: raise `VoornaamAlInGebruik` als een ANDERE actieve medewerker
    in `tenant` de voornaam al heeft (exclude self via `user_id`). Dezelfde
    regel als de form-buitendeur, hier als vangnet voor callers die de form
    overslaan (ADR-0002 twee lagen). Daarna `first_name` opslaan + auditen.
    """
    naam = voornaam.strip()

    bestaand = find_active_staff_by_voornaam(tenant, naam)
    if bestaand is not None and bestaand.user_id != user.pk:
        raise VoornaamAlInGebruik(f"Voornaam {naam!r} is al in gebruik in tenant {tenant.pk}.")

    oude_naam = user.first_name
    user.first_name = naam
    user.save(update_fields=["first_name"])

    log_activity(
        tenant=tenant,
        actor=user,
        action="voornaam_gewijzigd",
        target_type="user",
        target_id=user.pk,
        target_label=naam,
        changes={"first_name": {"old": oude_naam, "new": naam}},
    )
