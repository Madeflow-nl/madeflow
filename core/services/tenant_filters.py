"""Q-filters voor tenantcategorieën: demo, proef en live.

1. DEMO: ``is_demo=True``.
2. TRIAL: geen demo en geen eigen domein (leeg of een subdomein van het platform).
3. LIVE: geen demo en een eigen domein buiten ``settings.MADEFLOW_DOMAIN``.

Kerncode gebruikt deze filters; ``platform_admin`` importeert ze hier vandaan, zodat de
kern niet van de private beheerapp afhangt. Het platformdomein komt uit de settings en
wordt bij import vastgelegd.
"""

from __future__ import annotations

from django.conf import settings
from django.db.models import Q

_PLATFORM_DOMAIN: str = settings.MADEFLOW_DOMAIN

DEMO_Q = Q(is_demo=True)
LIVE_Q = Q(is_demo=False) & ~Q(domain="") & ~Q(domain__endswith=_PLATFORM_DOMAIN)
TRIAL_Q = Q(is_demo=False) & (Q(domain="") | Q(domain__endswith=_PLATFORM_DOMAIN))

# Varianten via een tenant-FK (prefix ``tenant__``).
LIVE_FK = (
    Q(tenant__is_demo=False) & ~Q(tenant__domain="") & ~Q(tenant__domain__endswith=_PLATFORM_DOMAIN)
)
