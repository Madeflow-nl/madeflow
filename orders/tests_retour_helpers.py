"""Testhulp voor retour per post: een heen-zending via de test-vervoerder."""

from __future__ import annotations

from typing import Any

from integrations.models import VervoerderKoppeling, Zending


def maak_heen_zending(tenant: Any, order: Any) -> Zending:
    """Heen-zending met extern id bij een actieve NepAdapter-koppeling (voorwaarde voor retour)."""
    koppeling = VervoerderKoppeling.objects.for_tenant(tenant).filter(
        provider="nep"
    ).first() or VervoerderKoppeling.objects.create(tenant=tenant, provider="nep")
    zending: Zending = Zending.objects.create(
        tenant=tenant,
        order=order,
        koppeling=koppeling,
        soort="pakket",
        referentie=f"HEEN-{order.pk}",
        extern_id=f"NEP-HEEN-{order.pk}",
        status="bezorgd",
    )
    return zending
