"""Forms voor payments views."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, gettext_lazy

from core.forms import DutchDecimalField, TenantForm
from core.models import Tenant
from core.services.oauth_state import consume_oauth_state_record
from payments.btcpay_transport import validate_btcpay_store_id
from payments.models import MolliePayout
from payments.outbound_url import OutboundUrlError, validate_outbound_url
from payments.services_betaalwijzes import BETAALWIJZES
from payments.services_btcpay import verify_btcpay_credentials
from products.models import PriceCategory


class MollieOAuthCallbackForm(forms.Form):
    """Valideert de Mollie OAuth-callback (host-vast op de landing-host).

    Bewust een plain ``forms.Form`` (geen ``TenantForm``): op de callback-host is
    er geen ``request.tenant``/sessie. De tenant komt uit het eenmalige,
    kortlevende ``state``-nonce; ``clean_state`` faalt fail-closed
    (ValidationError -> 400) bij een ontbrekend/verlopen/al-gebruikt nonce, een
    onbekende tenant of een provider-mismatch (bv. een Moneybird-nonce op de
    Mollie-callback), en stasht de resolved ``tenant`` in ``cleaned_data``.

    ``code`` is optioneel zodat een door de bakker geweigerde toestemming (Mollie
    redirect dan met ``error`` en zonder ``code``) niet als 400 eindigt maar als
    nette terugkeer; ``clean`` eist code-of-error.
    """

    code = forms.CharField(required=False)
    state = forms.CharField()
    error = forms.CharField(required=False)

    def clean_state(self) -> str:
        state: str = self.cleaned_data["state"]
        record = consume_oauth_state_record(state)
        if record is None:
            raise ValidationError("Ongeldige state parameter.")
        if record.provider != "mollie":
            raise ValidationError("Onverwachte provider in state.")
        try:
            tenant = Tenant.objects.get(pk=record.tenant_id)
        except Tenant.DoesNotExist:
            raise ValidationError("Onbekende bakkerij in state.") from None
        self.cleaned_data["tenant"] = tenant
        self.cleaned_data["return_to"] = record.return_to
        self.cleaned_data["record"] = record
        return state

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        # Alleen relevant als de state geldig was (anders is het form al invalid).
        if "tenant" in cleaned and not cleaned.get("code") and not cleaned.get("error"):
            raise ValidationError("Geen code en geen foutmelding in de callback.")
        return cleaned


class MollieWebhookForm(forms.Form):
    """Form voor Mollie webhook POST data.

    Mollie stuurt een POST met 'id' (payment ID of payment link ID).
    Geen TenantForm: tenant wordt resolved via het Payment/Invoice object.
    """

    id = forms.CharField()


class PayoutListForm(forms.Form):
    """GET-Form voor de Uitbetalingen-lijst: valideert de paginering.

    Geen TenantForm (leest alleen de querystring, geen tenant-data). Een
    ontbrekende of ongeldige ``page`` valt netjes terug op 1; een te hoog getal
    clamp't de view verder via ``Paginator.get_page``. Zo komt er geen raw
    ``request.GET.get`` in de view (ADR-0002, pre-commit-hook).
    """

    page = forms.IntegerField(required=False, min_value=1)

    @property
    def page_number(self) -> int:
        """Het gevraagde paginanummer, of 1 bij ontbreken/ongeldig."""
        if self.is_valid():
            return self.cleaned_data.get("page") or 1
        return 1


class TenantPaymentSettingsForm(TenantForm):
    """Form voor de Betalingen-tab in backoffice settings (COMMIT_12).

    Eén veld: `min_online_payment_amount` (decimaal, accepteert NL-komma).
    Bedrag onder deze grens betaalt klant bij ophalen ipv direct online.
    """

    min_online_payment_amount = DutchDecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.00"),
        error_messages={
            "min_value": gettext_lazy("Voer een bedrag van 0 of hoger in."),
            "invalid": gettext_lazy("Voer een geldig bedrag in."),
            "required": gettext_lazy("Bedrag is verplicht."),
        },
    )


class BtcpaySettingsForm(TenantForm):
    """Buitendeur voor de BTCPay-koppelkaart (Betalingen-tab, COMMIT_3).

    Alles-of-niets: alle vier velden zijn verplicht (halve config = veldfout,
    fail-closed; ``btcpay_configured`` kent geen halve staat). ``clean()``
    verifieert de key live tegen de store (patroon ``verify_mollie_api_key``)
    zodat een kapotte key NOOIT wordt opgeslagen. Ontkoppelen loopt niet via
    dit form maar via de aparte ``btcpay_disconnect``-knop.
    """

    btcpay_server_url = forms.URLField(
        error_messages={
            "required": gettext_lazy("Server-URL is verplicht."),
            "invalid": gettext_lazy("Voer een geldige URL in (bijv. https://btcpay.voorbeeld.nl)."),
        },
    )
    btcpay_store_id = forms.CharField(
        max_length=100,
        error_messages={"required": gettext_lazy("Store-ID is verplicht.")},
    )
    btcpay_api_key = forms.CharField(
        max_length=200,
        error_messages={"required": gettext_lazy("API-key is verplicht.")},
    )
    btcpay_webhook_secret = forms.CharField(
        max_length=200,
        error_messages={"required": gettext_lazy("Webhook-secret is verplicht.")},
    )

    def clean_btcpay_server_url(self) -> str:
        server_url: str = self.cleaned_data["btcpay_server_url"]
        try:
            validate_outbound_url(server_url)
        except OutboundUrlError:
            raise ValidationError(
                gettext("Gebruik een publiek bereikbare HTTPS-server zonder credentials.")
            ) from None
        return server_url

    def clean_btcpay_store_id(self) -> str:
        store_id: str = self.cleaned_data["btcpay_store_id"]
        try:
            return validate_btcpay_store_id(store_id)
        except ValueError:
            raise ValidationError(
                gettext("Store-ID mag alleen letters en cijfers bevatten.")
            ) from None

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        server_url = cleaned.get("btcpay_server_url")
        store_id = cleaned.get("btcpay_store_id")
        api_key = cleaned.get("btcpay_api_key")
        if not (server_url and store_id and api_key):
            return cleaned  # veldfouten staan er al (alles-of-niets)
        if not verify_btcpay_credentials(server_url, store_id, api_key):
            raise ValidationError(
                gettext(
                    "De BTCPay-koppeling werkt niet: controleer de server-URL, store-ID en API-key."
                )
            )
        return cleaned


class BtcpayNodeKeyForm(TenantForm):
    """Buitendeur voor de losse node-sleutel op een BESTAANDE BTCPay-koppeling.

    Apart van ``BtcpaySettingsForm``, dat alles-of-niets is en de vier
    koppelvelden live verifieert. Die kaart toont zichzelf alleen zolang er nog
    geen koppeling is; wie al gekoppeld is kon de node-sleutel dus niet kwijt
    zonder eerst te ontkoppelen (en daarmee de werkende koppeling te wissen).

    Leeg is een geldige waarde: dat wist de sleutel, waarmee de meting van de
    ontvangstruimte stopt en het recht om de node te bevragen wordt ingetrokken.
    Bewust intrekbaar zonder ontwikkelaar, want deze sleutel kan meer dan de
    koppelsleutel.
    """

    btcpay_lightning_api_key = forms.CharField(max_length=200, required=False)


class PayoutAckForm(TenantForm):
    """Buitendeur voor "Dit klopt - niet meer melden" op een onverklaard payout-verschil.

    Valideert dat de payout van déze tenant bestaat en status ``onverklaard`` heeft.
    Een sluitende/bijzonderheden/onderweg-payout kan niet verklaard worden (nette 400).
    De service-laag (`acknowledge_payout`) herhaalt deze check fail-closed (ADR-0002,
    twee lagen).
    """

    settlement_id = forms.CharField(max_length=64)

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        self.payout: MolliePayout | None = None

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        settlement_id = cleaned.get("settlement_id")
        tenant = self.tenant
        if not settlement_id or tenant is None:
            return cleaned

        payout = MolliePayout.objects.for_tenant(tenant).filter(settlement_id=settlement_id).first()
        if payout is None:
            raise ValidationError("Deze uitbetaling bestaat niet (meer).")
        if payout.reconciliation_status != MolliePayout.RECON_ONVERKLAARD:
            raise ValidationError(
                "Alleen een onverklaard verschil kan als verklaard worden weggezet."
            )

        self.payout = payout
        return cleaned


_MOLLIE_KEY_RE = re.compile(r"^(live|test)_[A-Za-z0-9]{20,}$")


class MollieKeyForm(forms.Form):
    """Buitendeur voor de self-service Mollie-key (onboarding Live-stap en Instellingen > Betalingen).

    Valideert alleen de VORM van de key (``live_``/``test_`` + alfanumeriek).
    Of de key echt werkt bepaalt de live test-call in ``payments.services_mollie_sleutel``
    (``verify_mollie_api_key``); zo wordt een kapotte key nooit opgeslagen.
    """

    mollie_api_key = forms.CharField(max_length=64, strip=True)

    def clean_mollie_api_key(self) -> str:
        key = (self.cleaned_data["mollie_api_key"] or "").strip()
        if not _MOLLIE_KEY_RE.match(key):
            raise ValidationError(
                "Dit lijkt geen geldige Mollie-key. Een key begint met 'live_' "
                "of 'test_', gevolgd door letters en cijfers."
            )
        return key


class KlantgroepBetaalwijzesForm(forms.Form):
    """Vinkjes ``payment_<code>_<pk>`` per klantgroep (kaart op de tab Betalingen).

    Velden worden per klantgroep van de tenant gemaakt; vinkjes voor groepen van een
    andere bakkerij bestaan dus niet als veld en worden genegeerd.
    """

    def __init__(self, *args: Any, tenant: Tenant, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._groepen = list(PriceCategory.objects.for_tenant(tenant).values_list("pk", flat=True))
        for pk in self._groepen:
            for code in BETAALWIJZES:
                self.fields[f"payment_{code}_{pk}"] = forms.BooleanField(required=False)

    def keuzes(self) -> dict[int, set[str]]:
        return {
            pk: {code for code in BETAALWIJZES if self.cleaned_data.get(f"payment_{code}_{pk}")}
            for pk in self._groepen
        }
