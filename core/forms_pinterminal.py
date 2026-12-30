"""Buitendeur-Form voor het koppelen van een Mollie-terminal aan een locatie.

De koppel-UI in instellingen → betalingen (mollie-pinterminal COMMIT_4). Django
Form, zoals de rest van settings; de tenant-scoping (terminal hoort bij dít
Mollie-account, locatie bij deze tenant) zit hier aan de buitendeur. Het opslaan
gebeurt via een ``MollieTerminal``-upsert; discovery (COMMIT_3) is de
authoritative bron voor label/brand/model — de browser-id wordt nooit vertrouwd.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.forms import TenantForm
from orders.models.location import PickupLocation
from payments.models import MollieTerminal
from payments.services_terminal import (
    DiscoveredTerminal,
    TerminalDiscoveryError,
    discover_terminals,
)


class CcvSleutelForm(TenantForm):
    """Buitendeur voor de CCV-sleutel van de bakkerij (CCV_7a).

    Alleen de vorm: gevuld, zonder witruimte. Of CCV de sleutel aanneemt toetst de dienst
    (``payments.services_ccv_settings.save_ccv_api_key``); die slaat een geweigerde sleutel
    niet op.
    """

    api_key = forms.CharField(
        max_length=200,
        strip=True,
        error_messages={"required": gettext_lazy("Vul de CCV-sleutel in.")},
    )

    def clean_api_key(self) -> str:
        api_key = str(self.cleaned_data["api_key"])
        if any(ch.isspace() for ch in api_key):
            raise forms.ValidationError(_("De sleutel mag geen spaties bevatten."))
        return api_key


class PinVandaagSleutelForm(TenantForm):
    """Buitendeur voor de Pin Vandaag-sleutel van de bakkerij (PV_7a).

    Alleen de vorm: sleutel en een terminal-ID om hem mee te controleren, zonder witruimte.
    Of Pin Vandaag de sleutel aanneemt toetst de dienst
    (``payments.services_pinvandaag_settings.save_pinvandaag_api_key``).
    """

    api_key = forms.CharField(
        max_length=200,
        strip=True,
        error_messages={"required": gettext_lazy("Vul de Pin Vandaag-sleutel in.")},
    )
    terminal_id = forms.CharField(
        max_length=64,
        strip=True,
        error_messages={
            "required": gettext_lazy("Vul het terminal-ID in; daarmee controleren we de sleutel.")
        },
    )

    def clean_api_key(self) -> str:
        api_key = str(self.cleaned_data["api_key"])
        if any(ch.isspace() for ch in api_key):
            raise forms.ValidationError(_("De sleutel mag geen spaties bevatten."))
        return api_key


class PinVandaagTerminalKoppelForm(TenantForm):
    """Buitendeur voor het koppelen van een Pin Vandaag-terminal (PV_7b).

    De eigenaar vult het terminal-ID uit PinPortal in. De locatie is gescoped op de bakkerij.
    De dienst (``payments.services_pinvandaag_settings.link_pinvandaag_terminal``) toetst
    alles nog een keer.
    """

    terminal_id = forms.CharField(max_length=64, strip=True)
    label = forms.CharField(max_length=200, strip=True)
    location = forms.ModelChoiceField(queryset=PickupLocation.objects.none())

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        assert self.tenant is not None, "PinVandaagTerminalKoppelForm vereist een tenant"
        location_field = self.fields["location"]
        assert isinstance(location_field, forms.ModelChoiceField)
        location_field.queryset = PickupLocation.objects.for_tenant(self.tenant)


class CcvTerminalKoppelForm(TenantForm):
    """Buitendeur voor het handmatig koppelen van een CCV-terminal (CCV_7b).

    CCV kan een terminal niet opvragen: de eigenaar vult in wat hij van CCV kreeg. De locatie
    is gescoped op de bakkerij; ip en poort horen bij elkaar. De dienst
    (``payments.services_ccv_settings.link_ccv_terminal``) toetst alles nog een keer.
    """

    terminal_id = forms.CharField(max_length=64, strip=True)
    management_system_id = forms.CharField(max_length=32, strip=True)
    label = forms.CharField(max_length=200, strip=True)
    location = forms.ModelChoiceField(queryset=PickupLocation.objects.none())
    ip = forms.GenericIPAddressField(required=False)
    port = forms.IntegerField(required=False, min_value=1, max_value=65535)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        assert self.tenant is not None, "CcvTerminalKoppelForm vereist een tenant"
        location_field = self.fields["location"]
        assert isinstance(location_field, forms.ModelChoiceField)
        location_field.queryset = PickupLocation.objects.for_tenant(self.tenant)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if bool(cleaned.get("ip")) != bool(cleaned.get("port")):
            raise forms.ValidationError(
                _("Vul ip-adres en poort allebei in, of laat ze allebei leeg.")
            )
        return cleaned


class PinTerminalKoppelForm(TenantForm):
    """Koppel een bij Mollie ontdekte terminal aan een ophaallocatie.

    Waarheids-contract (buitendeur, fail-closed, tenant-isolatie):
    - ``location`` is een ``ModelChoiceField`` gescoped op de tenant → een locatie
      van een andere tenant is een ongeldige keuze (400).
    - ``terminal_id`` wordt geverifieerd tegen ``discover_terminals(tenant)``: de
      terminal moet écht op het Mollie-account van déze tenant staan. De
      browser-waarden voor label/brand/model worden niet vertrouwd; die komen uit
      discovery.
    - Geen eigen Mollie-key (``ImproperlyConfigured``) of een Mollie-API-fout
      (``TerminalDiscoveryError``) → een nette, niet-technische form-fout; nooit
      stilzwijgend doorlaten.
    """

    terminal_id = forms.CharField(max_length=64)
    location = forms.ModelChoiceField(queryset=PickupLocation.objects.none())

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        assert self.tenant is not None, "PinTerminalKoppelForm vereist een tenant"
        location_field = self.fields["location"]
        assert isinstance(location_field, forms.ModelChoiceField)
        location_field.queryset = PickupLocation.objects.for_tenant(self.tenant)
        # Wordt in clean() gevuld met de authoritative discovery-rij.
        self._discovered: DiscoveredTerminal | None = None

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        terminal_id = cleaned.get("terminal_id")
        # Locatie-fout of leeg terminal_id: laat de veld-fouten staan, geen
        # Mollie-call op halve invoer.
        if not terminal_id or cleaned.get("location") is None:
            return cleaned

        assert self.tenant is not None  # gegarandeerd in __init__
        try:
            discovered = discover_terminals(self.tenant)
        except ImproperlyConfigured as exc:
            raise forms.ValidationError(
                _("Koppel eerst je eigen Mollie-sleutel voordat je een terminal koppelt.")
            ) from exc
        except TerminalDiscoveryError as exc:
            raise forms.ValidationError(
                _("De Mollie-terminals konden niet worden opgehaald. Probeer het later opnieuw.")
            ) from exc

        by_id = {terminal.terminal_id: terminal for terminal in discovered}
        match = by_id.get(terminal_id)
        if match is None:
            self.add_error("terminal_id", _("Deze terminal staat niet op je Mollie-account."))
            return cleaned

        self._discovered = match
        return cleaned

    def save(self) -> tuple[MollieTerminal, bool]:
        """Sla de koppeling op (upsert op tenant + Mollie + terminal-id) met discovery-data.

        Mag alleen na een geslaagde ``is_valid()`` worden aangeroepen.
        """
        assert self._discovered is not None, "save() vóór een geslaagde is_valid()"
        discovered = self._discovered
        return MollieTerminal.objects.update_or_create(
            tenant=self.tenant,
            provider=MollieTerminal.PROVIDER_MOLLIE,
            mollie_terminal_id=discovered.terminal_id,
            defaults={
                "location": self.cleaned_data["location"],
                "label": discovered.label,
                "brand": discovered.brand,
                "model_naam": discovered.model,
                "mode": discovered.mode,
                "last_status": discovered.status,
                "last_seen_at": timezone.now(),
            },
        )
