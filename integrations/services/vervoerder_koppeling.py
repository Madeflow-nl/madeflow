"""Koppelen, testen en loskoppelen van een vervoerder (docs/features/verzendkoppeling.md).

Fail-closed: een nieuwe key wordt eerst door ``controleer_verbinding`` gehaald en pas
bij succes opgeslagen. Elke actie in het activiteitenlog, nooit met de key erin.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from integrations.models import VervoerderKoppeling
from integrations.vervoerders.base import VervoerderFout
from integrations.vervoerders.registry import adapter_voor, beschikbare_providers

_TARGET = "vervoerder_koppeling"


def actieve_koppeling(tenant: Any) -> VervoerderKoppeling | None:
    """De actieve vervoerder-koppeling van deze tenant, of ``None``."""
    return (  # type: ignore[no-any-return]
        VervoerderKoppeling.objects.for_tenant(tenant).filter(is_active=True).order_by("pk").first()
    )


def log_vervoerder(
    tenant: Any,
    actor: Any,
    action: str,
    koppeling: VervoerderKoppeling,
    request: Any,
    **changes: Any,
) -> None:
    log_activity(
        tenant=tenant,
        actor=actor,
        action=action,
        target_type=_TARGET,
        target_id=koppeling.pk,
        target_label=koppeling.get_provider_display(),
        changes=changes or None,
        request=request,
    )


def _registreer_webhook(adapter: Any, koppeling: VervoerderKoppeling) -> None:
    """Statushooks laten binnenkomen (MyParcel); faalt dit, dan rolt het koppelen terug."""
    registreer = getattr(adapter, "registreer_webhook", None)
    if registreer is not None:
        from integrations.services.zending_status import webhook_url_voor

        registreer(webhook_url_voor(koppeling))


def koppel_vervoerder(
    *, tenant: Any, provider: str, api_key: str, actor: Any, request: Any = None
) -> VervoerderKoppeling:
    """Koppel of vervang de koppeling; ``VervoerderFout`` = niets opgeslagen."""
    api_key = (api_key or "").strip()
    if not api_key:
        raise VervoerderFout("Vul een API-key in.")
    if provider not in dict(beschikbare_providers()):
        raise VervoerderFout("Deze vervoerder kun je hier niet koppelen.")
    proef = VervoerderKoppeling(tenant=tenant, provider=provider, api_key=api_key, is_active=True)
    adapter = adapter_voor(proef)
    adapter.controleer_verbinding()
    with transaction.atomic():
        koppeling, _nieuw = VervoerderKoppeling.objects.for_tenant(tenant).get_or_create(
            tenant=tenant, provider=provider
        )
        _registreer_webhook(adapter, koppeling)
        koppeling.api_key = api_key
        koppeling.is_active = True
        koppeling.laatst_getest_at = timezone.now()
        koppeling.laatste_fout = ""
        koppeling.save()
    log_vervoerder(tenant, actor, "vervoerder_gekoppeld", koppeling, request, provider=provider)
    return koppeling  # type: ignore[no-any-return]


def test_vervoerder(*, tenant: Any, actor: Any, request: Any = None) -> str | None:
    """Test de actieve koppeling; ``None`` = in orde, anders de reden."""
    koppeling = actieve_koppeling(tenant)
    if koppeling is None:
        return "Er is nog geen vervoerder gekoppeld."
    try:
        adapter_voor(koppeling).controleer_verbinding()
    except VervoerderFout as exc:
        koppeling.laatste_fout = str(exc)[:500]
        koppeling.save(update_fields=["laatste_fout", "updated_at"])
        log_vervoerder(tenant, actor, "vervoerder_getest", koppeling, request, gelukt=False)
        return koppeling.laatste_fout
    koppeling.laatst_getest_at = timezone.now()
    koppeling.laatste_fout = ""
    koppeling.save(update_fields=["laatst_getest_at", "laatste_fout", "updated_at"])
    log_vervoerder(tenant, actor, "vervoerder_getest", koppeling, request, gelukt=True)
    return None


def ontkoppel_vervoerder(*, tenant: Any, actor: Any, request: Any = None) -> None:
    """Wis de key en zet de koppeling uit; de rij blijft (zendingen verwijzen ernaar)."""
    koppeling = actieve_koppeling(tenant)
    if koppeling is None:
        return
    koppeling.api_key = ""
    koppeling.is_active = False
    koppeling.save(update_fields=["api_key", "is_active", "updated_at"])
    log_vervoerder(tenant, actor, "vervoerder_ontkoppeld", koppeling, request)
