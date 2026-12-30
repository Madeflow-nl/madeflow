"""Voorbeeldlink: de eigenaar bekijkt een dichte winkel (docs/features/winkel-dicht.md).

De link draagt een ondertekend token (tenant, versie); de route zet het als cookie op het
shopdomein, omdat de sessie per host geldt. Een hogere ``winkel_voorbeeld_versie`` trekt alle
eerdere links en cookies in. De backoffice-kaart zet de deur open of dicht en maakt een nieuwe link.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.core import signing
from django.db.models import F

from core.models import Tenant
from core.services.activity_log import log_activity
from core.services.host_urls import host_url

SALT = "winkel-voorbeeld"
SCOPE = "winkel-voorbeeld"
MAX_AGE = 30 * 24 * 60 * 60
COOKIE = "winkel_voorbeeld"
PAD = "/winkel-voorbeeld/"


def gate_doel(tenant: Tenant) -> str:
    """Waar een bezoeker van een dichte winkel heen gaat, of leeg (dan 503).

    Alleen bij de Bestelmodule is het eigen domein een andere site dan de winkel
    (winkel op ``bestellen.{domein}``); bij ``full`` is het domein de winkel zelf en
    zou doorverwijzen een lus geven.
    """
    if tenant.domain and tenant.hosting_mode == Tenant.HOSTING_MODULE:
        return f"https://{tenant.domain}/"
    return ""


def maak_voorbeeld_token(tenant: Tenant) -> str:
    return signing.dumps(
        {"scope": SCOPE, "tenant": tenant.pk, "versie": tenant.winkel_voorbeeld_versie},
        salt=SALT,
    )


def voorbeeld_url(tenant: Tenant) -> str:
    return f"{host_url(tenant.get_shop_domain())}{PAD}{maak_voorbeeld_token(tenant)}/"


def voorbeeld_geldig(tenant: Tenant, waarde: object) -> bool:
    """Fail-closed: alleen een echt, onverlopen token van deze tenant en de huidige versie."""
    if not isinstance(waarde, str) or not waarde:
        return False
    try:
        data = signing.loads(waarde, salt=SALT, max_age=MAX_AGE)
    except (signing.BadSignature, ValueError, TypeError):
        return False
    return (
        isinstance(data, dict)
        and data.get("scope") == SCOPE
        and type(data.get("tenant")) is int
        and data["tenant"] == tenant.pk
        and type(data.get("versie")) is int
        and data["versie"] == tenant.winkel_voorbeeld_versie
    )


def winkel_dicht_kaart(tenant: Tenant) -> dict[str, object] | None:
    """Context voor de backoffice-kaart, of None als hij niet getoond hoort te worden.

    Zichtbaar bij een dichte winkel, of bij een winkel die nog nooit een bestelling had: een
    draaiende winkel kan zo niet per ongeluk dicht (platform kan het via de Django-admin).
    """
    from orders.models import Order

    if not tenant.winkel_dicht and Order.objects.filter(tenant=tenant).exists():
        return None
    return {
        "dicht": tenant.winkel_dicht,
        "doel": gate_doel(tenant).removeprefix("https://").rstrip("/"),
        "shopdomein": tenant.get_shop_domain(),
        "voorbeeld_url": voorbeeld_url(tenant) if tenant.winkel_dicht else "",
    }


def zet_winkel_dicht(tenant: Tenant, dicht: bool, actor: AbstractBaseUser) -> None:
    """Deur dicht of open; elke wijziging komt in de audit trail."""
    if tenant.winkel_dicht == dicht:
        return
    tenant.winkel_dicht = dicht
    tenant.save(update_fields=["winkel_dicht"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="winkel_dicht_gezet" if dicht else "winkel_geopend",
        target_type="tenant",
        target_id=tenant.pk,
        changes={"winkel_dicht": {"old": not dicht, "new": dicht}},
    )


def nieuwe_voorbeeldlink(tenant: Tenant, actor: AbstractBaseUser) -> str:
    """Hoogt de versie op (alle oude links en cookies vervallen) en geeft de nieuwe link."""
    Tenant.objects.filter(pk=tenant.pk).update(
        winkel_voorbeeld_versie=F("winkel_voorbeeld_versie") + 1
    )
    tenant.refresh_from_db(fields=["winkel_voorbeeld_versie"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="winkel_voorbeeldlink_vernieuwd",
        target_type="tenant",
        target_id=tenant.pk,
        changes={"versie": tenant.winkel_voorbeeld_versie},
    )
    return voorbeeld_url(tenant)
