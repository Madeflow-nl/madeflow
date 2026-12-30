"""CSRF-origin afleiding voor de multi-tenant hosts.

De kassa (POS-webapp) draait per tenant op een eigen host (``kassa.<domein>``)
met een host-only sessie (``SESSION_COOKIE_DOMAIN`` is bewust niet gezet). Custom-
domein-kassa's vallen buiten de ``*.madeflow.nl``-CSRF-wildcard uit ``deploy.py``,
waardoor Django 4+ de login-POST met een CSRF-403 ("Origin checking failed")
weigert terwijl de backoffice op hetzelfde domein wel werkt.

Deze helper leidt de ontbrekende trusted origins af uit ``ALLOWED_HOSTS``: elke
concrete ``kassa.*``-host die al een toegestane host is, krijgt zijn
``https://...``-origin. Geen DB-toegang nodig (draait op settings-importtijd),
geen per-tenant handwerk, en geen breder vertrouwen dan hosts die al in
``ALLOWED_HOSTS`` staan.
"""

from __future__ import annotations


def derive_kassa_csrf_origins(
    allowed_hosts: list[str],
    existing_origins: list[str],
) -> list[str]:
    """Geef de kassa-origins die nog aan ``CSRF_TRUSTED_ORIGINS`` ontbreken.

    Een host telt mee als hij letterlijk met ``"kassa."`` begint, dus niet de
    leading-dot-wildcard ``".madeflow.nl"``. Alleen ``https``: de kassa draait
    altijd achter TLS in deploy/prod. Idempotent: origins die al aanwezig zijn
    (of dubbel in ``allowed_hosts`` staan) komen niet terug.
    """
    extra: list[str] = []
    for host in allowed_hosts:
        if not host.startswith("kassa."):
            continue
        origin = f"https://{host}"
        if origin not in existing_origins and origin not in extra:
            extra.append(origin)
    return extra
