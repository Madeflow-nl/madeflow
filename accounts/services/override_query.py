"""Detectie-laag: welke klanten hebben een fulfilment-override?

Read-only query-helper, geen state-wijziging. Leidt de "heeft override"-conditie
af uit de single source of truth `OVERRIDABLE_FIELDS` (overridable.py), zodat een
toekomstig override-veld automatisch meedetecteert in filter en telling.

Twee consumers (latere commits):
- `customers/views/api.py`: `Exists(...filter(overrides_q()))`-annotatie op de lijst.
- `products/views_settings.py`: geaggregeerde afwijker-telling per klantgroep.

`overrides_q()` levert een veld-only `Q` zonder tenant; de caller past tenant-scope
toe (bv. via `CustomerAccount.objects.for_tenant(tenant)` of een `OuterRef`-filter).
De cascade-logica (`pricing/services.py`) wordt hier niet aangeraakt: we lezen de
override-velden, niet de effectieve waarde.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q
from django.utils.translation import gettext

from accounts.services.overridable import OVERRIDABLE_FIELDS, UNSET, attr_name_for

if TYPE_CHECKING:
    from accounts.models import CustomerAccount


def _override_specs() -> list[tuple[str, object, str]]:
    """(attr_name, inherit_marker, label) per is_override-veld.

    Fail-closed: een is_override-veld zonder expliciete `inherit_marker` (sentinel
    `UNSET`) levert een `ValueError`, zodat een vergeten marker nooit stilzwijgend
    verkeerd detecteert.
    """
    specs: list[tuple[str, object, str]] = []
    for key, spec in OVERRIDABLE_FIELDS.items():
        if not spec.is_override:
            continue
        if spec.inherit_marker is UNSET:
            raise ValueError(f"override-veld '{key}' mist een inherit_marker in OVERRIDABLE_FIELDS")
        specs.append((attr_name_for(key), spec.inherit_marker, spec.label))
    return specs


def overrides_q() -> Q:
    """OR-conditie "minstens één override ingevuld", opgebouwd uit de registry.

    Per is_override-veld `~Q(<attr>=<inherit_marker>)`, samengevoegd met OR.
    Tenant-loos: de caller past de tenant-scope toe.
    """
    condition = Q()
    for attr_name, marker, _label in _override_specs():
        condition |= ~Q(**{attr_name: marker})
    return condition


def deviating_fields(account: CustomerAccount) -> list[str]:
    """Labels van de override-velden waarop dit account van de klantgroep afwijkt."""
    labels: list[str] = []
    for attr_name, marker, label in _override_specs():
        if getattr(account, attr_name) != marker:
            labels.append(gettext(label))
    return labels
