"""De rode lijst: wat in geen enkele agent-sleutel mag (ADR-0019 Regel 2).

Twee lagen: ``agent_actie`` weigert elke actie op een rood model, en de guard-test
``tests/test_agent_rode_lijst.py`` faalt als een agent-view een rode module importeert.
Uitbreiden mag; inkrimpen alleen met een nieuwe ADR.
"""

from __future__ import annotations

# Hele apps die rood zijn: geld, accounts en platformbeheer, koppelingssleutels.
RODE_APPS = frozenset(
    {
        "accounts",
        "auth",
        "otp_totp",
        "otp_static",
        "payments",
        "platform_admin",
        "integrations",
        "sessions",
        "axes",
    }
)

# Losse modellen die rood zijn ("app_label.ModelNaam", hoofdletterongevoelig).
RODE_MODELLEN = frozenset(
    {
        "core.tenant",  # domein, 2FA-hoofdschakelaar, agent_api_actief
        "core.tenantstaff",  # medewerkers en rollen
        "core.totppolicy",
        "api.agenttoken",
        "api.agentinstelling",
        "api.agentlogboek",
        "api.agentlogboekanker",
        "api.agentlogboekip",
        "api.agentontgrendeling",
    }
)

# Modules die een agent-view nooit mag importeren (prefix-match).
RODE_MODULES = (
    "payments",
    "platform_admin",
    "integrations",
    "accounts.services.totp",
    "accounts.services.hercontrole",
    "api.services.agent_token",
    "core.services.staff_service",
    "core.services.encrypted_credentials",
)


class RodeLijstFout(Exception):
    """De actie raakt de rode lijst."""


def is_rood(model_label: str) -> bool:
    """``model_label`` is ``"app_label.ModelNaam"``."""
    label = model_label.lower()
    app = label.split(".", 1)[0]
    return app in RODE_APPS or label in RODE_MODELLEN


def is_rode_module(module: str) -> bool:
    return any(module == m or module.startswith(m + ".") for m in RODE_MODULES)
