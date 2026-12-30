"""Forms voor orders views."""

from __future__ import annotations

import json
from datetime import datetime, time
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, gettext_noop

from core.constants import (
    WINKEL_SYNONIEMEN_MAX,
)
from core.forms import BedragField, TenantForm
from core.models import Tenant
from core.services.oauth_state import consume_oauth_state_record
from orders.models import AccountingDriftFinding, DriftStatus, Order, RecordType
from orders.models.drift import ACKABLE_RECORD_TYPES
from orders.services.accounting_drift import ack_value_for

# "failed" dekt in de filter zowel `failed` als `failed_permanent` (zie de view):
# de bakker filtert op "gefaald", niet op de technische retry-substatus. Daarom is
# `failed_permanent` hier geen aparte filterwaarde.
_SYNC_STATUS_CHOICES = [
    ("skipped", "skipped"),
    ("pending", "pending"),
    ("synced", "synced"),
    ("failed", "failed"),
]


class InvoiceSyncStatusFilterForm(forms.Form):
    """Valideert de optionele accounting_sync_status-filter op de facturenlijst.

    Bewust een plain ``forms.Form`` (geen ``TenantForm``): het enige veld is een
    statische enum-keuze, geen tenant-gebonden invoer; de tenant-scoping gebeurt
    op de queryset in de view. ``required=False`` zodat een lege waarde gewoon
    geen filter toepast; een onbekende waarde maakt ``is_valid()`` False, waarna
    de view de filter negeert (geen 500, geen rauwe doorgifte).
    """

    accounting_sync_status = forms.ChoiceField(choices=_SYNC_STATUS_CHOICES, required=False)


_INVOICE_TAB_CHOICES = [
    ("alle", "alle"),
    ("open", "open"),
    ("verlopen", "verlopen"),
    ("betaald", "betaald"),
    ("niet_verstuurd", "niet_verstuurd"),
]


class InvoiceTabForm(forms.Form):
    """Valideert de tab-keuze op de facturenlijst.

    Plain ``forms.Form`` (geen ``TenantForm``): één statische enum-keuze, geen
    tenant-gebonden invoer; de tenant-scoping gebeurt op de queryset in de view.
    ``required=False`` zodat een ontbrekende of onbekende waarde fail-safe op
    "alle" valt (de view leest leeg/ongeldig als "alle"), nooit een 500 of
    rauwe doorgifte (ADR-0002).
    """

    tab = forms.ChoiceField(choices=_INVOICE_TAB_CHOICES, required=False)


class OAuthCallbackForm(forms.Form):
    """Valideert de OAuth2-callback van een boekhoudkoppeling (Moneybird/Exact).

    Bewuste afwijking van ``TenantForm``: op de callback-host (``madeflow.nl``)
    is er geen ``request.tenant`` - dat is juist de bug die deze flow oplost.
    De tenant komt uit het eenmalige, kortlevende ``state``-nonce (zie
    ``_consume_oauth_state``), niet uit de host of sessie. ``clean_state`` faalt
    fail-closed (ValidationError -> 400) bij een ontbrekend/verlopen/al-gebruikt
    nonce of een onbekende tenant-pk, en stasht de resolved ``tenant`` +
    ``provider`` in ``cleaned_data``.
    """

    code = forms.CharField()
    state = forms.CharField()

    def clean_state(self) -> str:
        state: str = self.cleaned_data["state"]
        record = consume_oauth_state_record(state)
        if record is None:
            raise ValidationError("Ongeldige state parameter.")
        try:
            tenant = Tenant.objects.get(pk=record.tenant_id)
        except Tenant.DoesNotExist:
            raise ValidationError("Onbekende bakkerij in state.") from None
        self.cleaned_data["tenant"] = tenant
        self.cleaned_data["provider"] = record.provider
        self.cleaned_data["return_to"] = record.return_to
        self.cleaned_data["record"] = record
        return state


class TochDatumForm(forms.Form):
    """De doorzetpoging op de orderdetail na een capaciteitsweigering (``?toch_datum=``).

    Naast de datum ook de locatie en het tijdsblok uit dezelfde poging, zodat
    "Toch verplaatsen" precies dat opnieuw verstuurt. ``toch_blok`` leeg betekent
    "geen vaste tijd"; afwezig betekent dat de poging het blok niet raakte.
    """

    toch_datum = forms.DateField()
    toch_locatie = forms.IntegerField(required=False, min_value=1)
    toch_blok = forms.TimeField(required=False, input_formats=["%H:%M"])
    # Het volle tijdsblok was in de geweigerde poging al bevestigd.
    toch_blok_vol = forms.BooleanField(required=False)


class OrderDetailEditForm(TenantForm):
    """Form voor pickup_date/pickup_location/pickup_time_start wijziging op order detail.

    Het tijdsblok (``pickup_time_start``) komt als "HH:MM"-string binnen of leeg
    ("- Geen voorkeur -" -> None). ``clean()`` checkt cross-field dat het blok
    bestaat voor (locatie, weekdag) en dat de capaciteit niet bereikt is; de
    capaciteit-rem is overrulebaar met ``force_capacity_override`` (de bakker
    bevestigde een vol blok in de modal). De service-laag herhaalt de
    capaciteit-gate fail-closed (ADR-0002 Regel 2).
    """

    pickup_date = forms.DateField(
        required=False,
        error_messages={"invalid": "Ongeldig datum formaat."},
    )
    pickup_location = forms.IntegerField(required=False)
    pickup_time_start = forms.CharField(required=False)
    force_capacity_override = forms.BooleanField(required=False)
    # Los van het volle tijdsblok hierboven: de bakker zet een datum door ondanks
    # de product- of deegpotcapaciteit (knop "Toch verplaatsen").
    force_date_capacity = forms.BooleanField(required=False)
    notify_customer = forms.CharField(required=False)

    def __init__(self, *args: Any, order: Order | None = None, **kwargs: Any) -> None:
        # De bestelling die verzet wordt, voor de dubbele-levering-check. Optioneel,
        # zodat een form zonder bestelling (tests, oude aanroepen) blijft werken.
        self.order = order
        super().__init__(*args, **kwargs)

    def clean_notify_customer(self) -> bool:
        """Of de klant een mail krijgt bij een datum-wijziging.

        Tri-state-veld dat de balie via de mail-modal zet: "true" (mailen),
        "false" (niet mailen), of afwezig/leeg. Default fail-safe: verzenden.
        Alleen een expliciete "false" onderdrukt de mail, zodat een ontbrekend
        veld (JS uit, of geen datum-wijziging) het bestaande gedrag (mailen)
        behoudt.
        """
        raw = (self.cleaned_data.get("notify_customer") or "").strip().lower()
        return raw != "false"

    def clean_pickup_time_start(self) -> time | None:
        """Parse "HH:MM" naar ``time``; leeg = None (Geen voorkeur)."""
        raw = (self.cleaned_data.get("pickup_time_start") or "").strip()
        if not raw:
            return None
        try:
            return datetime.strptime(raw, "%H:%M").time()
        except ValueError:
            raise ValidationError("Ongeldige tijd. Gebruik HH:MM.") from None

    # Weekdag -> Nederlandse naam, voor de open_days-foutmelding.
    _DAY_NAMES = {
        1: "maandag",
        2: "dinsdag",
        3: "woensdag",
        4: "donderdag",
        5: "vrijdag",
        6: "zaterdag",
        7: "zondag",
    }

    @staticmethod
    def _period_text(location: Any) -> str:
        """Leesbare periode, bijv. "van 19-09-2026 tot en met 19-09-2026"."""
        start, end = location.available_from, location.available_until
        if start is not None and end is not None:
            return f"van {start:%d-%m-%Y} tot en met {end:%d-%m-%Y}"
        if start is not None:
            return f"vanaf {start:%d-%m-%Y}"
        return f"tot en met {end:%d-%m-%Y}"

    def _validate_date_open(self, pdate: Any, location: Any, tenant: Tenant) -> None:
        """Weiger een afhaaldatum waarop de locatie dicht is.

        Twee redenen voor "dicht", in vaste volgorde:
        1. De gekozen weekdag valt buiten ``location.open_days`` (vaste sluitdag)
           en is geen extra open dag, of de datum valt buiten de
           beschikbaarheidsperiode van de locatie (``location.is_open_on``).
        2. De datum valt in een blokkerende sluiting/feestdag. Single source of
           truth daarvoor is ``announcements.services.blocked_dates_for`` (zelfde
           bron als de checkout-agenda); ``location`` mag de specifieke of - bij
           een tenant-brede sluiting - alle locaties dichtzetten.

        Raise ``ValidationError`` op ``pickup_date`` zodat de view de datum NIET
        half opslaat. De service-laag (`update_pickup_date`) herhaalt de
        sluitings-check fail-closed (ADR-0002 Regel 2).
        """
        if not location.is_regular_open_day(pdate) and not location.is_extra_open_on(pdate):
            raise ValidationError(
                {
                    "pickup_date": (
                        f"{location.name} is gesloten op "
                        f"{self._DAY_NAMES[pdate.isoweekday()]}. Kies een andere dag of locatie."
                    )
                }
            )
        if not location.is_within_period(pdate):
            raise ValidationError(
                {
                    "pickup_date": (
                        f"{location.name} is alleen beschikbaar "
                        f"{self._period_text(location)}. Kies een andere dag of locatie."
                    )
                }
            )
        from announcements.services import blocked_dates_for

        blocked = blocked_dates_for(tenant, location, start=pdate, end=pdate)
        if pdate in blocked:
            raise ValidationError(
                {
                    "pickup_date": (
                        f"De bakkerij is gesloten op {pdate.strftime('%d-%m-%Y')} "
                        f"({blocked[pdate]}). Kies een andere datum."
                    )
                }
            )

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        tenant = self.tenant

        # Cross-field: de locatie moet open zijn op de gekozen datum. Vóór de
        # tijdsblok-logica (die bij 'geen voorkeur' vroeg returnt) zodat de check
        # ook zonder tijdsblok loopt. Backstop voor de live JS-waarschuwing en
        # voorkomt dat de view de datum half opslaat (validatie vóór mutatie).
        pdate = cleaned.get("pickup_date") or (self.order.fulfilment_date if self.order else None)
        loc_pk = cleaned.get("pickup_location") or (
            self.order.pickup_location_id if self.order else None
        )
        is_delivery = self.order is not None and self.order.fulfilment_type == "delivery"
        if pdate and loc_pk and tenant is not None and not is_delivery:
            from orders.models import PickupLocation

            location = PickupLocation.objects.filter(
                tenant=tenant, is_active=True, pk=loc_pk
            ).first()
            if location is not None:
                self._validate_date_open(pdate, location, tenant)

        # Geen tweede levering van dezelfde vaste bestelling op die dag; de
        # service herhaalt dit fail-closed.
        if pdate and self.order is not None:
            from recurring_orders.services.order_link import (
                andere_levering_op,
                dubbele_levering_melding,
            )

            ander = andere_levering_op(self.order, pdate)
            if ander is not None:
                raise ValidationError({"pickup_date": dubbele_levering_melding(ander, pdate)})

        self._validate_slot_target(cleaned, pdate, loc_pk, is_delivery)
        return cleaned

    def _validate_slot_target(
        self, cleaned: dict[str, Any], pdate: Any, loc_pk: Any, is_delivery: bool
    ) -> None:
        tenant = self.tenant
        slot_start = (
            cleaned.get("pickup_time_start")
            if "pickup_time_start" in self.data
            else self.order.pickup_time_start if self.order else None
        )
        if tenant is None:
            return
        from orders.models import Order, PickupLocation
        from orders.services.order_slot_edit import validate_pickup_destination

        location = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=loc_pk, is_active=True).first()
        )
        if loc_pk and location is None:
            raise ValidationError({"pickup_location": "Ongeldige afhaallocatie."})
        slot_date = self.order.pickup_date if is_delivery and self.order else pdate
        if self.order is not None and (slot_date, loc_pk, slot_start) == (
            self.order.pickup_date,
            self.order.pickup_location_id,
            self.order.pickup_time_start,
        ):
            return
        try:
            validate_pickup_destination(
                self.order or Order(tenant=tenant),
                tenant=tenant,
                location=location,
                pickup_date=slot_date,
                slot_start=slot_start,
                force=bool(cleaned.get("force_capacity_override")),
            )
        except ValueError as exc:
            raise ValidationError({"pickup_time_start": str(exc)}) from exc
        return


class PickupSlotOptionsForm(TenantForm):
    """GET-params voor het slot-opties-fragment op de orderdetailpagina (htmx-achtig).

    Beide velden optioneel: zonder locatie of datum levert de view een lege
    blokkenlijst (alleen "- Geen voorkeur -"). De view valideert tenant-eigendom
    van de locatie zelf.
    """

    location_id = forms.IntegerField(required=False)
    date = forms.DateField(required=False, error_messages={"invalid": "Ongeldige datum."})


class OrderStatusUpdateForm(TenantForm):
    """Form voor status-update op een enkele order."""

    new_status = forms.CharField()
    cancellation_reason = forms.CharField(required=False)
    track_trace_code = forms.CharField(required=False)
    track_trace_url = forms.CharField(required=False)
    # Optionele reden bij een reverse ready_* -> processing (status terugzetten).
    revert_reason = forms.CharField(required=False, max_length=500)


class BulkStatusUpdateForm(TenantForm):
    """Form voor bulk status-update op meerdere orders.

    order_ids komen binnen via getlist (meerdere checkboxes met dezelfde naam).
    Parsing gebeurt in clean() via self.data.getlist().
    """

    new_status = forms.CharField()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        # self.data is een QueryDict (van request.POST) met getlist()
        getlist = getattr(self.data, "getlist", None)
        order_ids_raw: list[str] = getlist("order_ids") if getlist else []
        if not order_ids_raw:
            raise forms.ValidationError("No orders selected.")
        try:
            cleaned["order_ids"] = [int(oid) for oid in order_ids_raw]
        except (ValueError, TypeError):
            raise forms.ValidationError("Invalid order IDs provided.") from None
        return cleaned


class CancelOrderForm(TenantForm):
    """Form voor order annulering.

    Cross-field rule (ADR-0002 Regel 2 buitendeur): als ``refund=True`` is
    gekozen, moet de order een paid Mollie-betaling hebben. De service-laag
    (`OrderCancelService.cancel`) checkt dit ook fail-closed.
    """

    reason = forms.CharField(required=False)
    refund = forms.CharField(required=False)

    def __init__(
        self,
        *args: Any,
        tenant: Any = None,
        order: Order | None = None,
        **kwargs: Any,
    ) -> None:
        self.order = order
        super().__init__(*args, tenant=tenant, **kwargs)

    def clean_refund(self) -> bool:
        """Converteer 'true' string naar bool. Andere waarden zijn False."""
        return self.cleaned_data.get("refund") == "true"

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if cleaned.get("refund"):
            order = self.order
            has_paid_mollie_payment = bool(
                order
                and order.payments.filter(status="paid")
                .exclude(mollie_payment_id__isnull=True)
                .exclude(mollie_payment_id="")
                .exists()
            )
            if not has_paid_mollie_payment:
                raise ValidationError(
                    {"refund": "Refund niet mogelijk: geen Mollie-betaling op deze bestelling."}
                )
        return cleaned


class SnelStartConnectForm(TenantForm):
    """Form voor de SnelStart-connect (scenario B: 1 veld).

    De tenant levert alleen zijn eigen maatwerksleutel (client_key). De
    platform-brede primary_key (Ocp-Apim-Subscription-Key) komt uit
    ``settings.SNELSTART_PRIMARY_KEY``, niet uit dit formulier.
    """

    maatwerksleutel = forms.CharField()

    def clean_maatwerksleutel(self) -> str:
        value = str(self.cleaned_data["maatwerksleutel"]).strip()
        if not value:
            raise ValidationError(_("Vul je SnelStart-maatwerksleutel in."))
        return value


class SnelStartSelectAdminForm(TenantForm):
    """Form voor de administratie-keuze als een tenant >1 administratie heeft."""

    administration_id = forms.CharField()

    def clean_administration_id(self) -> str:
        value = str(self.cleaned_data["administration_id"]).strip()
        if not value:
            raise ValidationError(_("Kies een administratie."))
        return value


class SyncFrequencyForm(TenantForm):
    """Form voor sync frequency instelling."""

    sync_frequency = forms.CharField()


class AutoBookInvoicesForm(TenantForm):
    """Form voor de toggle 'facturen automatisch open boeken' (alleen Moneybird).

    required=False zodat een uitgevinkte toggle (veld afwezig) als False binnenkomt.
    """

    auto_book_invoices = forms.BooleanField(required=False)


class MoneybirdWebhookForm(forms.Form):
    """Form voor de geparste JSON-body van Moneybirds paid-webhook.

    Cross-domain endpoint op madeflow.nl: geen request.tenant; tenant wordt
    geresolveerd uit ``administration_id`` (lookup AccountingConfig) + verificatie
    van ``webhook_token``. Daarom base ``forms.Form``, geen ``TenantForm``.
    """

    administration_id = forms.CharField()
    webhook_token = forms.CharField()
    entity_id = forms.CharField()
    entity_type = forms.CharField()
    action = forms.CharField()


class AccountingExportForm(TenantForm):
    """Form voor boekhoudexport datum-range."""

    date_from = forms.DateField()
    date_to = forms.DateField()


class AccountingSyncForm(TenantForm):
    """Form voor accounting sync trigger."""

    period = forms.CharField(required=False)
    offset = forms.IntegerField(required=False)


class BatchPackingSlipForm(TenantForm):
    """Form voor batch packing slips (POST pad).

    selected_orders komen via getlist. format en action zijn optioneel.
    """

    format = forms.CharField(required=False)
    action = forms.CharField(required=False)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        getlist = getattr(self.data, "getlist", None)
        raw_ids: list[str] = getlist("selected_orders") if getlist else []
        if not raw_ids:
            raise forms.ValidationError("No orders selected.")
        try:
            cleaned["selected_orders"] = [int(oid) for oid in raw_ids]
        except (ValueError, TypeError):
            raise forms.ValidationError("Invalid order IDs provided.") from None
        return cleaned


# ---------------------------------------------------------------------------
# Settings forms (bestelproces + locaties tabs)
# ---------------------------------------------------------------------------


class ShippingFeeForm(TenantForm):
    """Onafhankelijk Form voor het shipping fee bedrag.

    Dit veld staat bewust LOS van BestelprocessForm zodat een ongeldige
    waarde de overige bestelproces-instellingen niet laat falen. Shipping
    fee wordt opgeslagen als ProductPrice (retail), niet op Tenant.
    """

    shipping_fee_amount = BedragField(
        required=False,
        min_value=0,
        error_messages={"invalid": gettext_lazy("Ongeldige waarde voor verzendkosten")},
    )


BEZORGDAG_KEUZES = [
    ("kiezen", gettext_noop("Ja, de klant kiest een dag")),
    ("versturen", gettext_noop("Nee, gewoon op de post")),
]
WEBSHOP_OPENING_KEUZES = [
    ("dag_vooraf", gettext_noop("Eerst dag en afhaalpunt kiezen (vers, op bestelling)")),
    ("winkel", gettext_noop("Direct naar de winkel, dag pas bij afrekenen (webwinkel, per post)")),
]
WINKEL_WEERGAVE_KEUZES = [
    ("raster", gettext_noop("Raster: alle producten onder elkaar")),
    ("rijen", gettext_noop("Rijen: per categorie een rij om door te schuiven")),
]
VERZENDDAG_KEUZES = [
    (1, "ma"),
    (2, "di"),
    (3, "wo"),
    (4, "do"),
    (5, "vr"),
    (6, "za"),
    (7, "zo"),
]


class BestelprocessForm(TenantForm):
    fulfilment_mode = forms.ChoiceField(
        required=False,
        choices=[
            ("pickup_only", "Alleen afhalen"),
            ("delivery_only", "Alleen bezorgen"),
            ("pickup_and_delivery", "Afhalen en bezorgen"),
        ],
    )
    cutoff_time = forms.TimeField(required=False, input_formats=["%H:%M"])
    order_cutoff_days = forms.IntegerField(min_value=0, max_value=7, required=False)
    production_lead_days = forms.IntegerField(min_value=0, max_value=7, required=False)
    # Checkbox: ontbreekt hij in de POST, dan is hij uit. Er post maar een
    # formulier naar deze tab, dus dat zet hem niet stil uit.
    extra_telt_in_limiet = forms.BooleanField(required=False)
    recurring_order_advance_days = forms.IntegerField(min_value=1, max_value=30, required=False)
    order_expiry_days = forms.IntegerField(min_value=1, max_value=30, required=False)
    free_shipping_threshold = BedragField(
        required=False,
        min_value=0,
        error_messages={"invalid": gettext_lazy("Ongeldige waarde voor gratis verzenddrempel")},
    )
    minimum_order_amount = BedragField(
        required=False,
        min_value=0,
        error_messages={"invalid": gettext_lazy("Ongeldige waarde voor minimum bestelbedrag")},
    )
    featured_product_count = forms.IntegerField(min_value=1, max_value=12, required=False)
    reviews_enabled = forms.BooleanField(required=False)
    baking_reminder_enabled = forms.BooleanField(required=False)
    selfservice_pickup_enabled = forms.BooleanField(required=False)
    require_payment_before_processing = forms.BooleanField(required=False)
    b2b_upsell_category = forms.IntegerField(required=False)
    # Kaart "Bezorgen en verzenden" (docs/features/verzenden-per-post.md). Radio,
    # zodat een ontbrekend veld nooit stil "versturen" betekent; de verborgen
    # marker onderscheidt "geen dag aangevinkt" van "kaart niet meegepost".
    bezorgdag_kiezen = forms.ChoiceField(required=False, choices=BEZORGDAG_KEUZES)
    verzenden_kaart = forms.BooleanField(required=False)
    webshop_opening = forms.ChoiceField(required=False, choices=WEBSHOP_OPENING_KEUZES)
    verzenddagen = forms.TypedMultipleChoiceField(
        required=False, coerce=int, choices=VERZENDDAG_KEUZES
    )
    # Kaart "Winkelweergave" (docs/features/winkelweergave.md); zonder marker
    # blijven de drie velden staan.
    winkel_kaart = forms.BooleanField(required=False)
    winkel_weergave = forms.ChoiceField(required=False, choices=WINKEL_WEERGAVE_KEUZES)
    winkel_synoniemen = forms.CharField(
        required=False, max_length=WINKEL_SYNONIEMEN_MAX, widget=forms.Textarea
    )
    tekst_even_op = forms.CharField(required=False, max_length=40)
    # Winkelpagina's (docs/features/winkelpaginas.md): vinkje en auteursregel.
    winkelpaginas_aan = forms.BooleanField(required=False)
    winkelpaginas_auteur = forms.CharField(required=False, max_length=120)

    def clean_winkelpaginas_auteur(self) -> str:
        tekst = " ".join(str(self.cleaned_data.get("winkelpaginas_auteur") or "").split())
        if "<" in tekst or ">" in tekst:
            raise forms.ValidationError(_("De naam mag geen < of > bevatten."))
        return tekst

    def clean_winkel_synoniemen(self) -> str:
        """Eén groep per regel; lege regels en dubbele spaties weg, geen HTML-tekens."""
        tekst: str = self.cleaned_data.get("winkel_synoniemen") or ""
        if "<" in tekst or ">" in tekst:
            raise forms.ValidationError(_("Synoniemen mogen geen < of > bevatten."))
        regels = []
        for regel in tekst.splitlines():
            woorden = [" ".join(woord.split()) for woord in regel.split(",")]
            if any(woorden):
                regels.append(", ".join(w for w in woorden if w))
        return "\n".join(regels)

    def clean(self) -> dict[str, Any]:
        """Wij versturen zonder één verzenddag kan niet: de klant krijgt dan nooit een dag."""
        cleaned: dict[str, Any] = super().clean() or {}
        if (
            cleaned.get("bezorgdag_kiezen") == "versturen"
            and cleaned.get("verzenden_kaart")
            and not cleaned.get("verzenddagen")
        ):
            self.add_error("verzenddagen", _("Kies minstens één verzenddag."))
        return cleaned


LOCATION_IMAGE_MAX_BYTES = 5 * 1024 * 1024  # 5 MB


class _RowsField(forms.Field):
    """Herhaald formulierveld: alle waarden met dezelfde naam, als lijst van strings."""

    widget = forms.MultipleHiddenInput

    def to_python(self, value: Any) -> list[str]:
        return [str(item).strip() for item in (value or [])]


class LocatieForm(TenantForm):
    """Form for creating/updating a PickupLocation.

    location_id is required=False omdat create geen ID heeft; update wel.
    """

    location_id = forms.IntegerField(required=False)
    name = forms.CharField(max_length=200, initial="Nieuwe locatie")
    type = forms.CharField(max_length=20)
    address = forms.CharField(max_length=500, required=False)
    phone = forms.CharField(max_length=20, required=False)
    opening_schedule = forms.CharField(widget=forms.HiddenInput, required=False)
    available_from = forms.DateField(required=False)
    available_until = forms.DateField(required=False)
    # Extra open dagen: één rij per dag (docs/features/extra-openingsdag.md).
    extra_date = _RowsField(required=False)
    extra_from = _RowsField(required=False)
    extra_until = _RowsField(required=False)
    is_active = forms.BooleanField(required=False)
    # Eigen verkooppunt (markt, tweede winkel); los van afhalen.
    is_eigen_verkooppunt = forms.BooleanField(required=False)
    # ImageField: Pillow weigert server-side niet-afbeeldingen (fail-closed),
    # niet afhankelijk van de Caddy-header. + grootte-check in clean_image.
    image = forms.ImageField(required=False)

    def clean_image(self) -> Any:
        upload = self.cleaned_data.get("image")
        if upload is None:
            return None
        if upload.size is None or upload.size > LOCATION_IMAGE_MAX_BYTES:
            raise forms.ValidationError(_("Maximaal 5 MB."))
        return upload

    def clean_opening_schedule(self) -> dict[str, Any]:
        raw = self.cleaned_data.get("opening_schedule", "")
        if not raw:
            return {}
        try:
            return json.loads(raw)  # type: ignore[no-any-return]
        except json.JSONDecodeError:
            return {}

    def clean(self) -> dict[str, Any]:
        """Periode: einde niet vóór begin, en geen periode op een locatie met vaste bestellingen.

        Het vangnet voor de vaste bestelling zelf staat in ``create_schedule`` en de
        herhaal-cron; hier voorkomen we dat bestaande afspraken na de einddatum vastlopen.
        """
        cleaned: dict[str, Any] = super().clean() or {}
        start, end = cleaned.get("available_from"), cleaned.get("available_until")
        if start and end and end < start:
            raise ValidationError(
                {"available_until": _("De einddatum mag niet vóór de begindatum liggen.")}
            )
        location_id = cleaned.get("location_id")
        location = None
        if location_id and self.tenant is not None:
            from orders.models import PickupLocation

            location = PickupLocation.objects.for_tenant(self.tenant).filter(pk=location_id).first()
        cleaned["extra_open_days"] = self._clean_extra_open_days(cleaned, location)
        if (start or end) and location is not None:
            from recurring_orders.services.temporary_location import open_recurring_count

            count = open_recurring_count(location)
            if count:
                raise ValidationError(
                    {
                        "available_from": _(
                            "%(naam)s heeft %(aantal)s lopende vaste bestelling(en). "
                            "Zet die eerst op een andere locatie voordat je een periode instelt."
                        )
                        % {"naam": location.name, "aantal": count}
                    }
                )
        return cleaned

    def _clean_extra_open_days(
        self, cleaned: dict[str, Any], location: Any
    ) -> dict[str, dict[str, str]]:
        """Rijen naar het JSON-veld; de open dagen volgen het ingestuurde weekschema."""
        from orders.services.extra_open_days import LocationDays, parse_extra_open_days

        schedule = cleaned.get("opening_schedule") or {}
        if not isinstance(schedule, dict):
            schedule = {}  # rommel: de modelvalidator meldt het weekschema zelf
        open_days = (
            [
                int(k)
                for k, v in schedule.items()
                if str(k).isdigit() and isinstance(v, dict) and v.get("open")
            ]
            if schedule
            else list(location.open_days or []) if location is not None else []
        )
        try:
            return parse_extra_open_days(
                cleaned.get("extra_date") or [],
                cleaned.get("extra_from") or [],
                cleaned.get("extra_until") or [],
                today=timezone.localdate(),
                location=LocationDays(
                    open_days=open_days,
                    available_from=cleaned.get("available_from"),
                    available_until=cleaned.get("available_until"),
                    existing=location.extra_open_days if location is not None else None,
                ),
            )
        except ValidationError as exc:
            raise ValidationError({"extra_date": exc.messages}) from None


class LocatieDeleteForm(TenantForm):
    location_id = forms.IntegerField()


class DriftAckForm(TenantForm):
    """Buitendeur voor "Dit klopt - niet meer melden" op een drift-afwijking.

    Valideert dat de aangewezen finding van déze tenant bestaat en status
    ``amount_mismatch`` heeft. Een verdwenen (``missing``) of sluitende (``ok``)
    boeking kan niet verklaard worden (nette 400). De service-laag
    (`acknowledge_drift_finding`) herhaalt deze check fail-closed (ADR-0002, twee lagen).
    """

    record_type = forms.ChoiceField(
        choices=[(v, lbl) for v, lbl in RecordType.choices if v in ACKABLE_RECORD_TYPES]
    )
    record_id = forms.IntegerField(min_value=1)

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        self.finding: AccountingDriftFinding | None = None

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        record_type = cleaned.get("record_type")
        record_id = cleaned.get("record_id")
        tenant = self.tenant
        if record_type is None or record_id is None or tenant is None:
            return cleaned

        finding = (
            AccountingDriftFinding.objects.for_tenant(tenant)
            .filter(record_type=record_type, record_id=record_id)
            .first()
        )
        if finding is None:
            raise ValidationError("Deze afwijking bestaat niet (meer).")
        # Ook zonder bedrag om vast te leggen (Exact-maand met een niet aangekomen dag) niet: de
        # service weigert dat ook, en dat gaf hier anders een 500 (koude blik ronde 5).
        if finding.status != DriftStatus.AMOUNT_MISMATCH or ack_value_for(finding) is None:
            raise ValidationError("Alleen een afwijkend bedrag kan als verklaard worden weggezet.")

        self.finding = finding
        return cleaned


# Het formulier Nieuwe bestelling woont in een eigen module; de her-export houdt
# ``from orders.forms import OrderCreateForm`` werkend.
from orders.forms_order_create import NewCustomerForm as NewCustomerForm  # noqa: E402
from orders.forms_order_create import OrderCreateForm as OrderCreateForm  # noqa: E402
