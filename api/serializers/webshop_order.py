"""Serializers voor de publieke order-flow van de webshop.

OrderCreate (input voor checkout) + OrderStatus (read-only public endpoint
op tracking-token). Geen backoffice; voor product-CRUD zie
``api/serializers/product_mgmt.py``.
"""

from __future__ import annotations

import re
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext, gettext_noop, ngettext
from rest_framework import serializers

from accounts.utils import get_customer_account
from core.constants import MAX_LINES_PER_ORDER, MAX_QUANTITY_PER_LINE
from core.email_fields import StrictEmailSerializerField
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from orders.services.adres_splitsen import splits_adres_nl, voorstel_tekst
from orders.services.boeking import boeking_betaalfout, boeking_mengfout
from orders.services.digitaal import digitaal_checkoutfout
from orders.services.verzenddag import webshop_klant_kiest_dag
from orders.services.webshop_checkout_guest import (
    guest_recurring_refusal,
    recurring_payment_refusal,
)
from payments.models import Payment
from products.models import PriceCategory, Product, ProductOption
from recurring_orders.models import (
    FREQUENCY_CHOICES,
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_SPECIFIC_WEEKDAYS,
)
from recurring_orders.models.template import PAYMENT_METHOD_CHOICES
from recurring_orders.services.consent import DIRECT_DEBIT_CONSENT_REQUIRED
from recurring_orders.services.mandate import PAYMENT_METHOD_DIRECT_DEBIT
from recurring_orders.services.temporary_location import temporary_location_refusal

_HUISNUMMER = re.compile(r"^[1-9]\d{0,4}$")
_TOEVOEGING = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 -]{0,9}$")


def _zonder_huisnummer(straat: str, nummer: str, toevoeging: str) -> tuple[str, str]:
    """Straat zonder een achteraan herhaald huisnummer; geeft (straat, toevoeging).

    Alleen precies dit nummer: "Plein 1944" met huisnummer 3 blijft staan. Staat er
    in de straat een toevoeging achter het nummer en is het toevoegingsveld leeg
    ("Dorpsstraat 12a", nummer 12), dan wordt dat de toevoeging: zo bedoelde de klant
    het. Spiegel in de browser: ``zonderHuisnummer`` (static/js/webshop/checkout-adres.js).
    """
    if toevoeging:
        staart = r"(?:\s*-?\s*" + re.escape(toevoeging) + ")?"
    else:
        staart = r"(?:\s*-?\s*([A-Za-z][A-Za-z0-9]{0,3}))?"
    gevonden = re.search(r"\s+" + re.escape(nummer) + staart + r"$", straat, flags=re.IGNORECASE)
    if gevonden is None or gevonden.start() == 0:
        return straat, toevoeging
    if not toevoeging and gevonden.lastindex:
        toevoeging = gevonden.group(1)
    return straat[: gevonden.start()], toevoeging


HUISNUMMER_MIST = gettext_noop(
    "We missen je huisnummer. Vul het in, dan kunnen we je pakket versturen."
)


class ShownOptionSerializer(serializers.Serializer):  # type: ignore[misc]
    """Welke taal en vertaalversie het mandje van een optie toonde; nooit tekst (COMMIT_49C001)."""

    option_id = serializers.IntegerField(min_value=1)
    language = serializers.ChoiceField(choices=["nl", "en", "de", "fr"])
    version = serializers.IntegerField(min_value=1, allow_null=True)


class OrderLineInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Serializer for order line input."""

    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY_PER_LINE)
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
        max_length=MAX_LINES_PER_ORDER,
    )
    custom_text = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default=None,
        max_length=500,
        help_text="Optionele persoonlijke tekst (tekst-op-product feature).",
    )
    # Ontbreekt bij het oude protocol; de service vergelijkt met de actuele tekst.
    shown_options = ShownOptionSerializer(
        many=True, required=False, allow_null=True, default=None, max_length=MAX_LINES_PER_ORDER
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Cross-field check: custom_text vereist allows_custom_text op product
        en lengte binnen `effective_custom_text_max_chars`. Lege tekst is altijd OK.
        Getoonde opties horen precies bij de gekozen opties, elk één keer.
        """
        shown = attrs.get("shown_options")
        if shown is not None:
            ids = [item["option_id"] for item in shown]
            if len(set(ids)) != len(ids) or set(ids) != set(attrs["selected_option_ids"]):
                raise serializers.ValidationError(
                    {"shown_options": "Getoonde opties horen niet bij de gekozen opties."}
                )
        text_raw = attrs.get("custom_text") or ""
        text = text_raw.strip()
        if not text:
            attrs["custom_text"] = None
            return attrs
        # Alleen een product van deze bakkerij: de foutmelding hieronder mag niets
        # prijsgeven over producten van een andere bakkerij (beveiligingscheck 16 nov 2026).
        tenant = getattr(self.context.get("request"), "tenant", None)
        product = (
            Product.objects.filter(pk=attrs["product_id"], tenant=tenant).first()
            if tenant is not None
            else None
        )
        if product is None:
            # Product-bestaan wordt elders gecheckt; hier alleen tekst-validatie.
            return attrs
        if not product.allows_custom_text:
            raise serializers.ValidationError(
                {"custom_text": gettext("Dit product staat geen persoonlijke tekst toe.")}
            )
        max_chars = product.effective_custom_text_max_chars()
        if len(text) > max_chars:
            raise serializers.ValidationError(
                {
                    "custom_text": ngettext(
                        "Tekst is te lang. Maximum is %(aantal)s teken.",
                        "Tekst is te lang. Maximum is %(aantal)s tekens.",
                        max_chars,
                    )
                    % {"aantal": max_chars}
                }
            )
        attrs["custom_text"] = text
        return attrs


class RecurringCheckoutIntentInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Alleen ritmeinput; klant en bronorder zijn uitsluitend server-side."""

    frequency = serializers.ChoiceField(choices=FREQUENCY_CHOICES)
    weekday_mask = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=6),
        required=False,
        default=list,
    )
    interval_days = serializers.IntegerField(
        min_value=1,
        max_value=365,
        required=False,
        allow_null=True,
        default=None,
    )
    start_date = serializers.DateField()
    payment_method = serializers.ChoiceField(
        choices=PAYMENT_METHOD_CHOICES,
        required=False,
        allow_blank=True,
        default="",
    )
    # Staat in de UI nooit vooraf aan. Een client kan zelf `true` sturen; het bewijs is
    # daarom tekstversie, tijdstip en IP (recurring_orders/services/consent.py).
    direct_debit_consent = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            forbidden = {"customer", "template_order"}.intersection(data)
            if forbidden:
                raise serializers.ValidationError(
                    dict.fromkeys(forbidden, "Dit veld wordt server-side bepaald.")
                )
        return super().to_internal_value(data)  # type: ignore[no-any-return]

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        mask = attrs["weekday_mask"]
        interval = attrs["interval_days"]
        frequency = attrs["frequency"]
        if attrs["payment_method"] == PAYMENT_METHOD_DIRECT_DEBIT and not attrs.get(
            "direct_debit_consent"
        ):
            raise serializers.ValidationError(
                {"direct_debit_consent": gettext(DIRECT_DEBIT_CONSENT_REQUIRED)}
            )
        if attrs["start_date"] < timezone.localdate():
            raise serializers.ValidationError(
                {"start_date": gettext("De vaste dag mag niet in het verleden liggen.")}
            )
        if len(set(mask)) != len(mask):
            raise serializers.ValidationError(
                {"weekday_mask": gettext("Weekdagen moeten uniek zijn.")}
            )
        if frequency == FREQUENCY_SPECIFIC_WEEKDAYS and (not mask or interval is not None):
            raise serializers.ValidationError(
                {"weekday_mask": gettext("Kies alleen één of meer vaste weekdagen.")}
            )
        if frequency == FREQUENCY_CUSTOM_INTERVAL and (mask or interval is None):
            raise serializers.ValidationError(
                {"interval_days": gettext("Kies alleen een interval van 1 tot en met 365 dagen.")}
            )
        if frequency not in {FREQUENCY_SPECIFIC_WEEKDAYS, FREQUENCY_CUSTOM_INTERVAL} and (
            mask or interval is not None
        ):
            raise serializers.ValidationError(
                {"frequency": gettext("Dit ritme gebruikt geen weekdagen of intervaldagen.")}
            )
        return attrs


class OrderCreateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Serializer for order creation."""

    # Klantgegevens
    customer_name = serializers.CharField(max_length=200)
    customer_email = StrictEmailSerializerField()
    customer_phone = serializers.CharField(max_length=50)

    # Order
    # Leeg mag alleen met een cadeau: de server zet het cadeaubroodje er zelf bij.
    lines = OrderLineInputSerializer(
        many=True, required=False, default=list, max_length=MAX_LINES_PER_ORDER
    )
    # digital: alleen recepten (per mail), zonder datum, adres of betaling.
    fulfilment_type = serializers.ChoiceField(choices=["pickup", "delivery", "counter", "digital"])
    # Leeg mag alleen bij een cadeau; bij EUR 0 is er geen betaalkeuze.
    payment_method = serializers.ChoiceField(
        choices=["cod", "mollie", "on_account", "bitcoin"],
        required=False,
        allow_blank=True,
        default="",
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=1000)

    # Pickup (verplicht bij fulfilment_type=pickup)
    pickup_date = serializers.DateField(required=False, allow_null=True)
    pickup_location_id = serializers.IntegerField(required=False, allow_null=True)
    # Gekozen tijdsblok (optioneel: leeg = "geen voorkeur" of geen tijdsblokken).
    pickup_time_start = serializers.TimeField(required=False, allow_null=True)

    # Delivery datum (verplicht bij fulfilment_type=delivery)
    delivery_date = serializers.DateField(required=False, allow_null=True)

    # Delivery (verplicht bij fulfilment_type=delivery)
    shipping_name = serializers.CharField(max_length=255, required=False, default="")
    shipping_company = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    shipping_address_1 = serializers.CharField(max_length=255, required=False, default="")
    # Klant bevestigt het voorstel van de server ("Klopt dit: Dorpsstraat 12 a?").
    # De delen zelf komen nooit van de client: de server splitst opnieuw.
    shipping_address_bevestigd = serializers.BooleanField(required=False, default=False)
    # Postcode + huisnummer eerst (docs/features/checkout-post.md, punt 6): dan is
    # shipping_address_1 alleen de straat en zet de server de adresregel samen.
    # Geen default: zonder deze velden (oude client, eigen bezorging) blijven de delen
    # op de order leeg (None) of komen ze uit het splitsen, zoals voorheen.
    shipping_house_number = serializers.CharField(max_length=5, required=False, allow_blank=True)
    shipping_house_number_suffix = serializers.CharField(
        max_length=10, required=False, allow_blank=True
    )
    shipping_postcode = serializers.CharField(max_length=32, required=False, default="")
    shipping_city = serializers.CharField(max_length=255, required=False, default="")
    shipping_country = serializers.CharField(max_length=2, required=False, default="NL")

    # Billing (optioneel factuuradres)
    billing_name = serializers.CharField(max_length=255, required=False, default="")
    billing_company = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    billing_address_1 = serializers.CharField(max_length=255, required=False, default="")
    billing_postcode = serializers.CharField(max_length=32, required=False, default="")
    billing_city = serializers.CharField(max_length=255, required=False, default="")
    billing_country = serializers.CharField(max_length=2, required=False, default="")
    billing_vat_id = serializers.CharField(
        max_length=50, required=False, default="", allow_blank=True
    )
    billing_kvk_number = serializers.CharField(
        max_length=20, required=False, default="", allow_blank=True
    )

    # Factuur gewenst
    wants_invoice = serializers.BooleanField(required=False, default=False)

    # Turnstile
    turnstile_token = serializers.CharField(required=False, default="", allow_blank=True)

    # Idempotency
    idempotency_key = serializers.UUIDField(required=False, allow_null=True, default=None)

    recurring_intent = RecurringCheckoutIntentInputSerializer(required=False)

    # Cadeau: handmatige code óf checkouttoken uit de mail; prijs blijft servergestuurd.
    gift_code = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=32, write_only=True
    )
    gift_token = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=512, write_only=True
    )
    # Actiecode (docs/features/actiecodes.md); geldigheid en drempel toetst de service.
    promo_code = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=40, write_only=True
    )

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        """Cross-field validation."""
        self._validate_rekeningklant(data)
        ft = data["fulfilment_type"]
        self._validate_gift(data)
        self._validate_promo(data)
        if ft == "pickup":
            if not data.get("pickup_date"):
                raise serializers.ValidationError({"pickup_date": "Required for pickup orders."})
            if not data.get("pickup_location_id"):
                raise serializers.ValidationError(
                    {"pickup_location_id": "Required for pickup orders."}
                )
        if ft == "delivery":
            self._validate_bezorging(data)
        recurring_intent = data.get("recurring_intent")
        if recurring_intent is not None:
            if ft != "pickup":
                raise serializers.ValidationError(
                    {
                        "recurring_intent": gettext(
                            "Alleen een afhaalbestelling kan worden herhaald."
                        )
                    }
                )
            pickup_date = data.get("pickup_date")
            if pickup_date is not None and recurring_intent["start_date"] <= pickup_date:
                raise serializers.ValidationError(
                    {
                        "recurring_intent": {
                            "start_date": gettext("Kies een datum na de afhaaldatum.")
                        }
                    }
                )
            self._validate_recurring_location(data)
            self._validate_recurring_eerste_dag(data, recurring_intent)
            self._validate_guest_recurring(data, recurring_intent)
        self._validate_pickup_time_start(data)
        self._validate_option_availability(data)
        self._validate_no_kassa_only_products(data)
        self._validate_boeking_los(data)
        self._validate_digitaal(data)
        return data

    def _validate_rekeningklant(self, data: dict[str, Any]) -> None:
        from orders.services.checkout_customer import rekeningklant_fout

        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if data["payment_method"] != "on_account" or tenant is None:
            return
        melding = rekeningklant_fout(
            tenant=tenant,
            account=get_customer_account(request),
            customer_email=data["customer_email"],
        )
        if melding is not None:
            raise serializers.ValidationError({"customer_email": melding})

    def _validate_digitaal(self, data: dict[str, Any]) -> None:
        """Buitendeur (ADR-0002 R2) voor recepten per mail; vangnet in ``place_webshop_order``.

        Regels en teksten uit ``orders.services.digitaal``. Alleen recepten: geen
        betaalwijze (gratis, geen factuur).
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        melding = digitaal_checkoutfout(tenant, data)
        if melding is not None:
            raise serializers.ValidationError({"lines": melding})
        if data["fulfilment_type"] == "digital":
            data["payment_method"] = ""

    def _validate_bezorging(self, data: dict[str, Any]) -> None:
        """Bezorgen: datum (als de klant kiest), adres, en bij post altijd een huisnummer."""
        if not data.get("delivery_date") and self._klant_kiest_dag():
            raise serializers.ValidationError({"delivery_date": "Required for delivery orders."})
        if not data.get("shipping_address_1"):
            raise serializers.ValidationError(
                {"shipping_address_1": "Required for delivery orders."}
            )
        if not data.get("shipping_city"):
            raise serializers.ValidationError({"shipping_city": "Required for delivery orders."})
        bevestigd = bool(data.get("shipping_address_bevestigd"))
        nieuwe_checkout = "shipping_house_number" in self.initial_data and not bevestigd
        # _klant_kiest_dag kost een query: alleen vragen als er geen huisnummer is.
        if data.get("shipping_house_number") and not bevestigd:
            self._adres_uit_delen(data)
        elif nieuwe_checkout and not self._klant_kiest_dag():
            # Nieuwe checkout met een leeg huisnummer: niet gaan raden uit de straat.
            raise serializers.ValidationError({"shipping_house_number": gettext(HUISNUMMER_MIST)})
        else:
            # Oude client, eigen bezorging, of de klant bevestigde het voorstel van de
            # server: de server splitst zelf, meegestuurde delen tellen niet.
            data.pop("shipping_house_number", None)
            data.pop("shipping_house_number_suffix", None)
            self._splits_adres(data)
        if not data.get("shipping_house_number") and not self._klant_kiest_dag():
            # Post zonder huisnummer: geen label (order 186). Voordeur dicht.
            raise serializers.ValidationError({"shipping_house_number": gettext(HUISNUMMER_MIST)})

    def validate_fulfilment_type(self, soort: str) -> str:
        """Toonbankverkoop hoort bij de kassa, niet bij de openbare webshop.

        ``counter`` slaat de controle op beschikbaarheid, besteltijd en capaciteit over.
        De webshop biedt het nergens aan; wie het van buitenaf meestuurt krijgt een nee
        (besluit 17 nov 2026 na de beveiligingscheck). De kassa en het ophaalpunt hebben
        eigen ingangen.
        """
        if soort == "counter":
            raise serializers.ValidationError("Dit besteltype is hier niet beschikbaar.")
        return soort

    def validate_shipping_house_number(self, nummer: str) -> str:
        nummer = nummer.strip()
        if nummer and not _HUISNUMMER.match(nummer):
            raise serializers.ValidationError(
                gettext("Vul alleen het huisnummer in, bijvoorbeeld 12.")
            )
        return nummer

    def validate_shipping_house_number_suffix(self, toevoeging: str) -> str:
        toevoeging = " ".join(toevoeging.split())
        if toevoeging and not _TOEVOEGING.match(toevoeging):
            raise serializers.ValidationError(
                gettext("Vul bij toevoeging alleen letters of cijfers in.")
            )
        return toevoeging

    def _adres_uit_delen(self, data: dict[str, Any]) -> None:
        """Straat, huisnummer en toevoeging los: de adresregel volgt eruit, niet andersom.

        Zelfde samenstelling als ``vul_adres_aan`` (orders/services/adres_aanvullen.py),
        zodat pakbon, factuur en label hetzelfde adres tonen. Typte de klant (of de
        browser) het nummer ook in het straatveld, dan gaat het daar af: nooit
        "Dorpsstraat 12 12" op het label.
        """
        nummer = data["shipping_house_number"]
        toevoeging = data.get("shipping_house_number_suffix", "")
        straat, toevoeging = _zonder_huisnummer(
            " ".join(data["shipping_address_1"].split()), nummer, toevoeging
        )
        delen = (straat, nummer, toevoeging)
        regel = " ".join(deel for deel in delen if deel)
        if len(regel) > 255:
            raise serializers.ValidationError(
                {"shipping_address_1": gettext("Dit adres is te lang.")}
            )
        data["shipping_street"] = straat
        data["shipping_house_number_suffix"] = toevoeging
        data["shipping_address_1"] = regel

    def _splits_adres(self, data: dict[str, Any]) -> None:
        """Adres in één regel naar straat, nummer en toevoeging (verzenden per post).

        Zeker: delen opslaan. Twijfel bij post zonder klantdag: zonder bevestiging een
        400 met het voorstel, met bevestiging het voorstel van de server opslaan.
        Twijfel bij gewoon bezorgen: geen fout (huidig gedrag), delen leeg.
        """
        delen = splits_adres_nl(data["shipping_address_1"])
        if not delen.zeker:
            if self._klant_kiest_dag():
                return
            if not data.get("shipping_address_bevestigd"):
                raise serializers.ValidationError(
                    {
                        "shipping_address_1": voorstel_tekst(delen),
                        "adres_voorstel": {
                            "straat": delen.straat,
                            "nummer": delen.nummer,
                            "toevoeging": delen.toevoeging,
                        },
                    }
                )
        data["shipping_street"] = delen.straat
        data["shipping_house_number"] = delen.nummer
        data["shipping_house_number_suffix"] = delen.toevoeging

    def _klant_kiest_dag(self) -> bool:
        """Kiest de klant bij bezorgen zelf een dag? Zonder request: ja (huidig gedrag).

        Bij post zonder klantdag zet de server de verzenddag (``post_plan`` in
        ``create_order``); een meegestuurde datum wordt daar genegeerd.
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return True
        return webshop_klant_kiest_dag(tenant, get_customer_account(request))

    def _validate_gift(self, data: dict[str, Any]) -> None:
        """Buitendeur voor de cadeau-meerveldregels; vangnet in ``prepare_webshop_gift``."""
        from gifts.services.checkout import gift_credential_from
        from gifts.services.quote import gift_input_errors
        from promotions.services.checkout import is_free_promo_only, is_promo_only

        credential = gift_credential_from(data)
        if not credential.present:
            # Alleen het actiecode-cadeau (deeplink) mag zonder regels; afhalen zonder betaling.
            if not data["lines"] and not is_promo_only(data):
                raise serializers.ValidationError(
                    {"lines": gettext("Voeg minstens één product toe.")}
                )
            if not data["payment_method"] and not is_free_promo_only(data):
                raise serializers.ValidationError(
                    {"payment_method": self.fields["payment_method"].error_messages["required"]}
                )
            return
        errors = gift_input_errors(
            credential,
            fulfilment_type=data["fulfilment_type"],
            recurring=data.get("recurring_intent") is not None,
        )
        if errors:
            raise serializers.ValidationError(errors)

    def _validate_promo(self, data: dict[str, Any]) -> None:
        """Buitendeur: formaat, niet bij een vaste bestelling, niet met een cadeau.

        Plus de regels van de code zelf (``promo_rule_errors``): alleen het cadeau vanaf
        € 0, bezorgen alleen met "Ook per post", maximum. Vangnet: ``prepare_webshop_promo``
        en ``redeem_promo_into_order`` (onder de rijlock).
        """
        from gifts.services.checkout import gift_credential_from
        from promotions.codes import normalize_promo_code
        from promotions.services.checkout import promo_input_errors, promo_rule_errors

        errors = promo_input_errors(
            data.get("promo_code", ""),
            has_gift=gift_credential_from(data).present,
            recurring=data.get("recurring_intent") is not None,
        )
        if errors:
            raise serializers.ValidationError(errors)
        data["promo_code"] = normalize_promo_code(data.get("promo_code", ""))
        tenant = getattr(self.context.get("request"), "tenant", None)
        rule_errors = promo_rule_errors(tenant, data) if tenant is not None else {}
        if rule_errors:
            raise serializers.ValidationError(rule_errors)

    def _validate_recurring_location(self, data: dict[str, Any]) -> None:
        """Buitendeur: geen herhaalwens op een tijdelijke afhaallocatie.

        Het vangnet staat in ``save_checkout_intent`` en ``create_schedule``.
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        location = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=data["pickup_location_id"]).first()
        )
        refusal = temporary_location_refusal(location)
        if refusal is not None:
            raise serializers.ValidationError({"recurring_intent": refusal})

    def _validate_recurring_eerste_dag(
        self, data: dict[str, Any], recurring_intent: dict[str, Any]
    ) -> None:
        """Buitendeur: de gekozen vaste dag moet kunnen (afhaalpunt open, producten te krijgen).

        Vóór de betaling, zodat de klant nooit betaalt voor een vaste bestelling die nooit
        levert (koude blik 5 okt). Vangnet in `save_checkout_intent` en `create_schedule`.
        """
        from recurring_orders.services.eerste_dag import fout_eerste_dag_bij

        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        location = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=data["pickup_location_id"]).first()
        )
        producten = (
            Product.objects.for_tenant(tenant)
            .filter(pk__in={line["product_id"] for line in data["lines"]})
            .select_related("parent")
        )
        fout = fout_eerste_dag_bij(
            location,
            producten,
            recurring_intent["start_date"],
            recurring_intent["frequency"],
            list(recurring_intent.get("weekday_mask") or []),
        )
        if fout:
            raise serializers.ValidationError({"recurring_intent": {"start_date": fout}})

    def _validate_guest_recurring(
        self, data: dict[str, Any], recurring_intent: dict[str, Any]
    ) -> None:
        """Buitendeur (ADR-0002 R2) voor de betaalwijze van een herhaalwens.

        Zelfde regels en teksten als het vangnet in de checkout-service: een gast
        via ``guest_recurring_refusal``, een ingelogde klant via
        ``recurring_payment_refusal`` (incasso nooit met afhalen of bitcoin). Het bedrag boven nul
        kan pas na het rekenen van de order en staat alleen in de service.
        """
        request = self.context.get("request")
        if request is None:
            return
        if get_customer_account(request) is not None:
            refusal = recurring_payment_refusal(
                data["payment_method"], recurring_intent.get("payment_method", "")
            )
        else:
            refusal = guest_recurring_refusal(
                tenant=request.tenant,
                recurring_intent=recurring_intent,
                order_payment_method=data["payment_method"],
            )
        if refusal is not None:
            raise serializers.ValidationError({"recurring_intent": refusal})

    def _resolve_customer_price_category(self, request: Any) -> PriceCategory | None:
        """Prijscategorie van de ingelogde klant, anders de tenant-default.

        Afgeleid van het account/de klant (server-side), NOOIT van client-input,
        zodat een gemanipuleerde request geen andere categorie kan forceren.
        """
        account = get_customer_account(request)
        if account and account.is_active and account.customer.price_category_id:
            return account.customer.price_category
        return PriceCategory.objects.filter(tenant=request.tenant, is_default=True).first()

    def _validate_option_availability(self, data: dict[str, Any]) -> None:
        """Buitendeur (ADR-0002 R2): weiger een optie die voor de klant-categorie
        onbeschikbaar is (`resolve_option_adjustment` -> None). Het fail-closed
        vangnet zit ook in `order_create` (COMMIT_3) voor callers die dit overslaan.

        Categorie één keer geresolved, opties één keer geladen met geprefetchte
        `category_prices`, zodat de helper geen losse query per optie doet.
        """
        from pricing.services import resolve_option_adjustment

        option_ids = {
            oid for line in data["lines"] for oid in (line.get("selected_option_ids") or [])
        }
        if not option_ids:
            return
        request = self.context.get("request")
        if request is None:
            return
        price_category = self._resolve_customer_price_category(request)
        if price_category is None:
            return
        options = ProductOption.objects.filter(
            id__in=option_ids, lijst__tenant=request.tenant
        ).prefetch_related("category_prices")
        for opt in options:
            if resolve_option_adjustment(opt, price_category) is None:
                raise serializers.ValidationError(
                    {
                        "selected_option_ids": gettext(
                            "Optie '%(naam)s' is niet beschikbaar voor jouw prijscategorie."
                        )
                        % {"naam": opt.name}
                    }
                )

    def _validate_no_kassa_only_products(self, data: dict[str, Any]) -> None:
        """Buitendeur (ADR-0002 R2): de webshop weigert een alleen-kassa-product
        (eigen vlag OF categorie-vlag). De kassa mag het juist wel verkopen, dus de
        blokkade zit hier aan de webshop-kant en NIET in de gedeelde ``create_order``.
        Het fail-closed vangnet zit in ``create_order_view`` vlak voor de service-
        aanroep. Hergebruikt de COMMIT_2-definitie ``ProductQuerySet.kassa_only``.
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        product_ids = {line["product_id"] for line in data["lines"]}
        if Product.objects.for_tenant(tenant).filter(pk__in=product_ids).kassa_only().exists():
            raise serializers.ValidationError(
                {"lines": gettext("Een of meer producten zijn alleen aan de kassa verkrijgbaar.")}
            )

    def _validate_boeking_los(self, data: dict[str, Any]) -> None:
        """Buitendeur (ADR-0002 R2): een boeking staat alleen en wordt vooraf betaald.

        Regels en teksten uit ``boeking_mengfout`` en ``boeking_betaalfout``; het
        fail-closed vangnet zit in ``place_webshop_order``. Zie
        docs/features/boeking-product.md.
        """
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        product_ids = [line["product_id"] for line in data["lines"]]
        melding = boeking_mengfout(tenant, product_ids)
        if melding is not None:
            raise serializers.ValidationError({"lines": melding})
        melding = boeking_betaalfout(tenant, product_ids, data["payment_method"])
        if melding is not None:
            raise serializers.ValidationError({"payment_method": melding})

    def _validate_pickup_time_start(self, data: dict[str, Any]) -> None:
        """Cross-field: gekozen tijdsblok moet bestaan en (snel-falend) niet vol zijn.

        Business rule aan de buitendeur (ADR-0002 R2); de definitieve, locking
        capaciteit-gate zit fail-closed in de service (COMMIT_6). De fail-fast hier
        kijkt alleen naar bevestigde orders (geen holds), zodat een klant met een
        geldige hold nooit ten onrechte geweigerd wordt. Leeg = altijd OK.
        """
        from orders.services.slot_capacity import count_slot_usage, get_effective_capacity

        slot_start = data.get("pickup_time_start")
        if slot_start is None:
            return
        pickup_date = data.get("pickup_date")
        location_id = data.get("pickup_location_id")
        if not pickup_date or not location_id:
            raise serializers.ValidationError(
                {
                    "pickup_time_start": gettext(
                        "Een tijdsblok hoort bij een afhaaldatum en -locatie."
                    )
                }
            )
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return
        location = PickupLocation.objects.for_tenant(tenant).filter(pk=location_id).first()
        slot = (
            None
            if location is None
            else PickupSlot.objects.for_tenant(tenant)
            .filter(location=location, weekday=pickup_date.isoweekday(), start_time=slot_start)
            .first()
        )
        if slot is None or location is None:
            raise serializers.ValidationError(
                {
                    "pickup_time_start": gettext(
                        "Dit tijdsblok bestaat niet voor deze locatie en dag."
                    )
                }
            )
        usage = count_slot_usage(tenant, location, pickup_date, slot_start)
        capacity = get_effective_capacity(
            tenant.default_slot_capacity, location.slot_capacity_override, slot.capacity_override
        )
        if usage >= capacity:
            raise serializers.ValidationError(
                {"pickup_time_start": gettext("Dit tijdsblok is vol. Kies een ander blok.")}
            )


class OrderLineStatusSerializer(serializers.Serializer):  # type: ignore[misc]
    """Read-only serializer for order line in status response."""

    product_name = serializers.CharField(source="product.name", read_only=True)
    quantity = serializers.IntegerField(read_only=True)
    total_incl_vat = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    def get_total_incl_vat(self, obj: OrderLine) -> str:
        """Return line total including VAT as string."""
        return str(obj.line_total_incl_vat)

    def get_image_url(self, obj: OrderLine) -> str:
        """Return product image URL or empty string when missing."""
        if obj.product and obj.product.image:
            return str(obj.product.image.url)
        return ""


class OrderStatusSerializer(serializers.Serializer):  # type: ignore[misc]
    """
    Read-only serializer for public order status endpoint.

    Exposes minimal PII — only customer first name, no email/phone/address.
    """

    order_number = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    status_label = serializers.SerializerMethodField()
    fulfilment_type = serializers.CharField(read_only=True)
    pickup_date = serializers.DateField(read_only=True)
    pickup_location = serializers.SerializerMethodField()
    items = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    total_tax = serializers.SerializerMethodField()
    payment_method = serializers.CharField(read_only=True)
    payment_status = serializers.SerializerMethodField()
    customer_first_name = serializers.SerializerMethodField()
    verzending = serializers.SerializerMethodField()
    retour = serializers.SerializerMethodField()
    herroepen = serializers.SerializerMethodField()

    def get_herroepen(self, obj: Order) -> dict[str, Any] | None:
        """Knop "Herroepen" bij post (``orders.services.bedenktijd.herroepen_stand``), geen query."""
        from orders.services.bedenktijd import herroepen_stand

        return herroepen_stand(obj)

    def get_retour(self, obj: Order) -> dict[str, Any] | None:
        """Retourformulier bij post (``orders.services.retour_aanmelden.retour_stand``)."""
        from orders.services.retour_aanmelden import retour_stand

        return retour_stand(obj)

    def get_verzending(self, obj: Order) -> dict[str, Any] | None:
        """Volgstappen bij post (``shop.services.volgstappen``); ``None`` voor de rest. Geen adres."""
        from dataclasses import asdict

        from shop.services.volgstappen import volgstappen

        stand = volgstappen(obj)
        return asdict(stand) if stand else None

    def get_status_label(self, obj: Order) -> str:
        """Statuswoord voor de klant (`shop.services.klant_status`), niet het bakkerswoord."""
        from shop.services.klant_status import klant_statuslabel

        return klant_statuslabel(obj)

    def get_pickup_location(self, obj: Order) -> str | None:
        """Return pickup location name or None for delivery."""
        if obj.pickup_location:
            return obj.pickup_location.name
        return None

    def get_items(self, obj: Order) -> list[dict[str, Any]]:
        """Return order lines with product info."""
        lines = obj.lines.select_related("product").all()
        return list(OrderLineStatusSerializer(lines, many=True).data)

    def get_total(self, obj: Order) -> str:
        """Return order total as string."""
        return str(obj.total)

    def get_total_tax(self, obj: Order) -> str:
        """Return total tax as string."""
        return str(obj.total_tax or "0.00")

    def get_payment_status(self, obj: Order) -> str:
        """
        Derive payment status from Payment model.

        - paid_via_split_parent → "paid" (kind van een betaalde split, voldaan via
          de moeder; heeft geen eigen Payment-record, zou anders "pending" geven)
        - EUR 0 zonder betaalwijze (cadeauorder) → "paid": niets te betalen
        - payment_method == "on_account" → "on_account"
        - payment_method == "cod" → "cod"
        - Otherwise: look up latest Payment record status.
        """
        if obj.paid_via_split_parent or obj.needs_no_payment:
            return "paid"
        payment_method = (obj.payment_method or "").strip()
        if payment_method == "on_account":
            return "on_account"
        if payment_method == "cod":
            return "cod"
        payment: Payment | None = obj.payments.order_by("-created_at").first()
        if payment is None:
            return "pending"
        if payment.status == "paid":
            return "paid"
        if payment.status == "pending":
            return "pending"
        # failed, cancelled, expired, refunded
        return "not_paid"

    def get_customer_first_name(self, obj: Order) -> str:
        """
        Return only the customer's first name.

        Priority: billing_name, then customer.name, then empty string.
        """
        if obj.billing_name:
            parts = obj.billing_name.split()
            if parts:
                return parts[0]
        if obj.customer and obj.customer.name:
            parts = obj.customer.name.split()
            if parts:
                return parts[0]
        return ""
