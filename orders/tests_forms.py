"""Dedicated form tests voor orders forms."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.http import QueryDict

from core.services.oauth_state import store_oauth_state
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.forms import (
    AccountingExportForm,
    AccountingSyncForm,
    AutoBookInvoicesForm,
    BatchPackingSlipForm,
    BulkStatusUpdateForm,
    CancelOrderForm,
    InvoiceSyncStatusFilterForm,
    InvoiceTabForm,
    LocatieDeleteForm,
    LocatieForm,
    MoneybirdWebhookForm,
    NewCustomerForm,
    OAuthCallbackForm,
    OrderCreateForm,
    OrderDetailEditForm,
    OrderStatusUpdateForm,
    PickupSlotOptionsForm,
    ShippingFeeForm,
    SnelStartConnectForm,
    SyncFrequencyForm,
)


class OrderCreateFormTest(MadeFlowTestCase):
    """Tests voor OrderCreateForm."""

    def test_valid_minimal(self) -> None:
        """Minimale geldige data: counter order."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 2}]),
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["fulfilment_type"], "counter")
        self.assertEqual(form.cleaned_data["payment_method"], "cod")
        self.assertIsNone(form.cleaned_data["existing_customer"])
        self.assertIsNone(form.cleaned_data["pickup_date"])

    def test_valid_pickup_all_fields(self) -> None:
        """Pickup order met alle velden ingevuld."""
        data = {
            "fulfilment_type": "pickup",
            "customer_type": "existing",
            "existing_customer": "42",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "pickup_date": "2026-04-15",
            "pickup_location": "7",
            "payment_method": "on_account",
            "notes": "Extra brood",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["existing_customer"], 42)
        self.assertEqual(form.cleaned_data["pickup_date"], date(2026, 4, 15))
        self.assertEqual(form.cleaned_data["pickup_location"], 7)
        self.assertEqual(form.cleaned_data["notes"], "Extra brood")

    def test_valid_delivery(self) -> None:
        """Delivery order met delivery_date."""
        data = {
            "fulfilment_type": "delivery",
            "customer_type": "existing",
            "existing_customer": "10",
            "order_lines_json": json.dumps([{"product_id": 3, "quantity": 5}]),
            "delivery_date": "2026-04-20",
            "payment_method": "on_account",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["delivery_date"], date(2026, 4, 20))

    def test_pos_restore_state_optional_passthrough(self) -> None:
        """pos_restore_state is optioneel en wordt onveranderd doorgegeven.

        Het veld is echo-only (re-display na een fout) en kent geen validatie,
        dus er is geen invalid-scenario; getest worden aanwezig + afwezig.
        """
        blob = json.dumps({"orderLines": [], "notes": "x"})
        base = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
        }
        # Aanwezig -> geldig en passthrough in cleaned_data.
        form = OrderCreateForm({**base, "pos_restore_state": blob}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["pos_restore_state"], blob)
        # Afwezig -> nog steeds geldig (optioneel).
        form2 = OrderCreateForm(base, tenant=self.tenant)
        self.assertTrue(form2.is_valid(), form2.errors)
        self.assertEqual(form2.cleaned_data["pos_restore_state"], "")

    def test_allow_capacity_override_defaults_to_false(self) -> None:
        """Fail-closed: zonder het veld gaat er niets boven de cap doorheen."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["allow_capacity_override"])

    def test_allow_capacity_override_accepts_the_checkbox_value(self) -> None:
        """De tweede POST (na "Toch doorzetten") zet de vlag op True."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
            "allow_capacity_override": "on",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["allow_capacity_override"])

    def test_invalid_fulfilment_type(self) -> None:
        """Ongeldige fulfilment_type wordt afgewezen."""
        data = {
            "fulfilment_type": "teleport",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("fulfilment_type", form.errors)

    def test_invalid_payment_method(self) -> None:
        """Ongeldig betaalmiddel wordt afgewezen."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "bitcoin",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("payment_method", form.errors)

    def test_invalid_order_lines_json_not_json(self) -> None:
        """Ongeldige JSON wordt afgewezen."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": "not json",
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_lines_json", form.errors)

    def test_invalid_order_lines_json_not_array(self) -> None:
        """JSON dat geen array is wordt afgewezen."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps({"product_id": 1}),
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_lines_json", form.errors)

    def test_empty_order_lines_json_is_valid(self) -> None:
        """Lege order_lines_json passeert form (business check in view)."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": "",
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["order_lines_json"], "")

    def test_invalid_pickup_date_format(self) -> None:
        """Ongeldig datumformaat wordt afgewezen."""
        data = {
            "fulfilment_type": "pickup",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "pickup_date": "not-a-date",
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_date", form.errors)

    def test_invalid_existing_customer_not_int(self) -> None:
        """Niet-numerieke existing_customer wordt afgewezen."""
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "existing_customer": "abc",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
        }
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("existing_customer", form.errors)

    def _betaalverzoek_data(self, **overrides: Any) -> dict[str, Any]:
        data = {
            "fulfilment_type": "pickup",
            "customer_type": "existing",
            "existing_customer": str(self.customer.pk),
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "pickup_date": "2026-04-15",
            "pickup_location": "7",
            "payment_method": "mollie",
        }
        data.update(overrides)
        return data

    def test_betaalverzoek_valid_with_key_and_email(self) -> None:
        """Betaalverzoek geldig als tenant een Mollie-key heeft en de klant e-mail."""
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        form = OrderCreateForm(self._betaalverzoek_data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["payment_method"], "mollie")

    def test_betaalverzoek_rejected_without_mollie_key(self) -> None:
        """Zonder Mollie-koppeling: betaalverzoek geweigerd aan de voordeur."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        form = OrderCreateForm(self._betaalverzoek_data(), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Mollie", "; ".join(str(e) for e in form.non_field_errors()))

    def test_betaalverzoek_rejected_customer_without_email(self) -> None:
        """Bestaande klant zonder e-mail: betaalverzoek geweigerd."""
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        form = OrderCreateForm(self._betaalverzoek_data(), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("e-mailadres", "; ".join(str(e) for e in form.non_field_errors()))

    def test_wants_invoice_flag_accepted(self) -> None:
        """Het factuur-vinkje komt als bool in cleaned_data."""
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        form = OrderCreateForm(self._betaalverzoek_data(wants_invoice="1"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["wants_invoice"])

    def test_betaalverzoek_rejected_without_selected_customer(self) -> None:
        """Betaalverzoek zonder geselecteerde klant (counter/systeemklant-pad) geweigerd."""
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])
        data = self._betaalverzoek_data(existing_customer="")
        form = OrderCreateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Selecteer een klant", "; ".join(str(e) for e in form.non_field_errors()))


class NewCustomerFormTest(MadeFlowTestCase):
    """Tests voor NewCustomerForm."""

    def test_valid(self) -> None:
        """Geldige nieuwe klant data."""
        data = {
            "new_customer_name": "Jan Bakker",
            "new_customer_email": "jan@bakker.nl",
            "new_customer_phone": "0612345678",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["new_customer_name"], "Jan Bakker")
        self.assertEqual(form.cleaned_data["new_customer_email"], "jan@bakker.nl")

    def test_valid_without_phone(self) -> None:
        """Telefoon is optioneel."""
        data = {
            "new_customer_name": "Jan Bakker",
            "new_customer_email": "jan@bakker.nl",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_missing_name(self) -> None:
        """Naam is verplicht met custom foutmelding."""
        data = {
            "new_customer_email": "jan@bakker.nl",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("new_customer_name", form.errors)
        self.assertIn(
            "Vul een naam in voor de nieuwe klant.",
            form.errors["new_customer_name"],
        )

    def test_invalid_missing_email(self) -> None:
        """Email is verplicht met custom foutmelding."""
        data = {
            "new_customer_name": "Jan Bakker",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("new_customer_email", form.errors)
        self.assertIn(
            "Vul een e-mailadres in voor de nieuwe klant.",
            form.errors["new_customer_email"],
        )

    def test_invalid_bestaand_emailadres_wordt_geweigerd(self) -> None:
        """Een e-mail die al bij een klant hoort weigert aan de voordeur."""
        Customer.objects.create(
            tenant=self.tenant, name="Bestaande Klant", email="bestaat@bakker.nl"
        )
        data = {
            "new_customer_name": "Nieuwe Poging",
            "new_customer_email": "bestaat@bakker.nl",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("new_customer_email", form.errors)
        self.assertIn(
            "Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant.",
            form.errors["new_customer_email"],
        )

    def test_invalid_bestaand_emailadres_is_hoofdletterongevoelig(self) -> None:
        """De duplicaat-check matcht ongeacht hoofdletters."""
        Customer.objects.create(tenant=self.tenant, name="Bestaande Klant", email="jan@bakker.nl")
        data = {
            "new_customer_name": "Nieuwe Poging",
            "new_customer_email": "JAN@BAKKER.NL",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn(
            "Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant.",
            form.errors["new_customer_email"],
        )

    def test_invalid_emailformaat_geeft_eigen_melding(self) -> None:
        """Een onleesbaar e-mailadres weigert met de invalid-melding."""
        data = {
            "new_customer_name": "Jan Bakker",
            "new_customer_email": "geen-email",
        }
        form = NewCustomerForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn(
            "Vul een geldig e-mailadres in.",
            form.errors["new_customer_email"],
        )


class OrderDetailEditFormTest(MadeFlowTestCase):
    """Tests voor OrderDetailEditForm."""

    def test_valid_empty(self) -> None:
        """Beide velden leeg is geldig (optioneel)."""
        data: dict[str, str] = {}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_date_format(self) -> None:
        """Ongeldig datumformaat wordt afgewezen."""
        data = {"pickup_date": "morgen"}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_date", form.errors)

    def test_invalid_location_not_int(self) -> None:
        """Niet-numerieke locatie wordt afgewezen."""
        data = {"pickup_location": "abc"}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_location", form.errors)

    def test_pickup_time_start_empty_is_geen_voorkeur(self) -> None:
        """Leeg tijdsblok is geldig en coerct naar None (Geen voorkeur)."""
        data = {"pickup_time_start": ""}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["pickup_time_start"])

    def test_pickup_time_start_invalid_format(self) -> None:
        """Een onparseerbare tijd wordt afgewezen op het tijdsblok-veld."""
        data = {"pickup_time_start": "kwart over tien"}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_time_start", form.errors)

    def test_notify_customer_false_suppresses(self) -> None:
        """Expliciete 'false' coerct naar bool False (balie koos niet-mailen)."""
        data = {"pickup_date": "2026-04-20", "notify_customer": "false"}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["notify_customer"], False)

    def test_notify_customer_defaults_true_when_absent(self) -> None:
        """Afwezig/leeg notify_customer is fail-safe True (mailen blijft default)."""
        data = {"pickup_date": "2026-04-20"}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["notify_customer"], True)

    def test_closed_day_for_location_invalid(self) -> None:
        """Datum op een dag dat de locatie dicht is wordt op pickup_date afgewezen."""
        from orders.models import PickupLocation

        loc = PickupLocation.objects.create(
            name="Weekwinkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
            open_days=[1, 2, 3, 4, 5],
        )
        # 13 juni 2026 = zaterdag (isoweekday 6): locatie gesloten.
        data = {"pickup_date": "2026-06-13", "pickup_location": str(loc.id)}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_date", form.errors)

    def test_open_day_for_location_valid(self) -> None:
        """Datum op een open dag van de locatie is geldig."""
        from orders.models import PickupLocation

        loc = PickupLocation.objects.create(
            name="Weekwinkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
            open_days=[1, 2, 3, 4, 5],
        )
        # 12 juni 2026 = vrijdag (isoweekday 5): open.
        data = {"pickup_date": "2026-06-12", "pickup_location": str(loc.id)}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_closed_via_announcement_invalid(self) -> None:
        """Datum die in een blokkerende sluiting valt wordt op pickup_date afgewezen."""
        from announcements.models import Announcement
        from orders.models import PickupLocation

        loc = PickupLocation.objects.create(
            name="Weekwinkel", type="shop", is_active=True, tenant=self.tenant
        )
        Announcement.objects.create(
            tenant=self.tenant,
            title="Zomersluiting",
            body="Vakantie",
            start_date=date(2026, 6, 12),
            end_date=date(2026, 6, 14),
            is_active=True,
            blocks_orders=True,
        )
        # 12 juni 2026 valt binnen de sluiting (open weekdag, maar dicht).
        data = {"pickup_date": "2026-06-12", "pickup_location": str(loc.id)}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pickup_date", form.errors)
        self.assertIn("gesloten", str(form.errors["pickup_date"]).lower())

    def test_date_outside_announcement_window_valid(self) -> None:
        """Een datum buiten de sluitingsperiode is geldig (sluiting blokkeert alleen zijn bereik)."""
        from announcements.models import Announcement
        from orders.models import PickupLocation

        loc = PickupLocation.objects.create(
            name="Weekwinkel", type="shop", is_active=True, tenant=self.tenant
        )
        Announcement.objects.create(
            tenant=self.tenant,
            title="Zomersluiting",
            body="Vakantie",
            start_date=date(2026, 6, 12),
            end_date=date(2026, 6, 14),
            is_active=True,
            blocks_orders=True,
        )
        # 15 juni 2026 ligt buiten de sluiting.
        data = {"pickup_date": "2026-06-15", "pickup_location": str(loc.id)}
        form = OrderDetailEditForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)


class PickupSlotOptionsFormTest(MadeFlowTestCase):
    """Tests voor PickupSlotOptionsForm (GET-params van het opties-fragment)."""

    def test_valid_with_location_and_date(self) -> None:
        data = {"location_id": "5", "date": "2026-06-08"}
        form = PickupSlotOptionsForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["location_id"], 5)
        self.assertEqual(form.cleaned_data["date"], date(2026, 6, 8))

    def test_invalid_date(self) -> None:
        data = {"location_id": "5", "date": "geen-datum"}
        form = PickupSlotOptionsForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("date", form.errors)


class OrderStatusUpdateFormTest(MadeFlowTestCase):
    """Tests voor OrderStatusUpdateForm."""

    def test_valid(self) -> None:
        """Status met optionele velden."""
        data = {
            "new_status": "processing",
            "cancellation_reason": "",
            "track_trace_code": "3S12345",
            "track_trace_url": "https://track.example.com/3S12345",
        }
        form = OrderStatusUpdateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["new_status"], "processing")
        self.assertEqual(form.cleaned_data["track_trace_code"], "3S12345")

    def test_valid_minimal(self) -> None:
        """Alleen new_status is verplicht."""
        data = {"new_status": "cancelled"}
        form = OrderStatusUpdateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_missing_status(self) -> None:
        """Lege status is ongeldig."""
        data: dict[str, str] = {"new_status": ""}
        form = OrderStatusUpdateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("new_status", form.errors)

    def test_valid_with_revert_reason(self) -> None:
        """Revert met geldige (optionele) revert_reason is valid."""
        data = {
            "new_status": "processing",
            "revert_reason": "Klant vraagt uitstel naar morgen",
        }
        form = OrderStatusUpdateForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["revert_reason"], "Klant vraagt uitstel naar morgen")

    def test_invalid_revert_reason_too_long(self) -> None:
        """revert_reason boven max_length=500 is ongeldig."""
        data = {"new_status": "processing", "revert_reason": "x" * 501}
        form = OrderStatusUpdateForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("revert_reason", form.errors)


class BulkStatusUpdateFormTest(MadeFlowTestCase):
    """Tests voor BulkStatusUpdateForm."""

    def test_valid(self) -> None:
        """Geldige bulk update met meerdere order IDs."""
        qd = QueryDict(mutable=True)
        qd["new_status"] = "processing"
        qd.setlist("order_ids", ["1", "2", "3"])
        form = BulkStatusUpdateForm(qd, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["order_ids"], [1, 2, 3])
        self.assertEqual(form.cleaned_data["new_status"], "processing")

    def test_invalid_no_order_ids(self) -> None:
        """Geen order IDs geselecteerd."""
        qd = QueryDict(mutable=True)
        qd["new_status"] = "processing"
        form = BulkStatusUpdateForm(qd, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_invalid_non_numeric_ids(self) -> None:
        """Niet-numerieke order IDs worden afgewezen."""
        qd = QueryDict(mutable=True)
        qd["new_status"] = "processing"
        qd.setlist("order_ids", ["abc", "def"])
        form = BulkStatusUpdateForm(qd, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_invalid_missing_status(self) -> None:
        """Lege status is ongeldig."""
        qd = QueryDict(mutable=True)
        qd["new_status"] = ""
        qd.setlist("order_ids", ["1"])
        form = BulkStatusUpdateForm(qd, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("new_status", form.errors)


class CancelOrderFormTest(MadeFlowTestCase):
    """Tests voor CancelOrderForm.

    Cross-field rule (ADR-0002 R2 buitendeur): refund=True vereist een paid
    Mollie-betaling op de order. Form is_valid moet daarvan False worden.
    """

    def _make_order(self, payment_method: str = "cod") -> Any:
        from orders.models import Order, PickupLocation

        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Loc form", type="shop", is_active=True
        )
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method=payment_method,
            order_date=date(2026, 3, 15),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 16),
            pickup_location=location,
        )

    def test_valid_without_refund(self) -> None:
        data = {"reason": "", "refund": "false"}
        form = CancelOrderForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["refund"])

    def test_valid_empty(self) -> None:
        """Alle velden optioneel."""
        form = CancelOrderForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_refund_string_not_true_coerces_to_false(self) -> None:
        """Andere refund-waarden dan 'true' coercen naar False zonder crash."""
        form = CancelOrderForm({"refund": "ja"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["refund"])

    def test_valid_refund_with_paid_mollie_payment(self) -> None:
        """refund=true op order met paid Mollie-payment: is_valid True."""
        from payments.models import Payment

        order = self._make_order(payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_form_test",
        )
        form = CancelOrderForm(
            {"reason": "Klant wil terug", "refund": "true"},
            tenant=self.tenant,
            order=order,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["refund"])

    def test_invalid_refund_no_paid_mollie_payment(self) -> None:
        """refund=true op order zonder paid Mollie-payment: ValidationError op refund."""
        order = self._make_order(payment_method="cod")
        form = CancelOrderForm({"refund": "true"}, tenant=self.tenant, order=order)
        self.assertFalse(form.is_valid())
        self.assertIn("refund", form.errors)
        self.assertIn("Refund niet mogelijk", form.errors["refund"][0])

    def test_invalid_refund_without_order_argument(self) -> None:
        """refund=true zonder order=... in init: defensief False (geen crash)."""
        form = CancelOrderForm({"refund": "true"}, tenant=self.tenant)
        # Geen order betekent geen refundable payment, dus cross-field faalt.
        self.assertFalse(form.is_valid())
        self.assertIn("refund", form.errors)


class SnelStartConnectFormTest(MadeFlowTestCase):
    """Tests voor SnelStartConnectForm (scenario B: 1 veld maatwerksleutel)."""

    def test_valid(self) -> None:
        form = SnelStartConnectForm({"maatwerksleutel": "ck-456"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_missing_key(self) -> None:
        form = SnelStartConnectForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("maatwerksleutel", form.errors)


class SyncFrequencyFormTest(MadeFlowTestCase):
    """Tests voor SyncFrequencyForm."""

    def test_valid(self) -> None:
        data = {"sync_frequency": "per_invoice"}
        form = SyncFrequencyForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_empty(self) -> None:
        form = SyncFrequencyForm({"sync_frequency": ""}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class AccountingExportFormTest(MadeFlowTestCase):
    """Tests voor AccountingExportForm."""

    def test_valid(self) -> None:
        data = {"date_from": "2026-04-01", "date_to": "2026-04-10"}
        form = AccountingExportForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["date_from"], date(2026, 4, 1))

    def test_invalid_date(self) -> None:
        data = {"date_from": "nope", "date_to": "2026-04-10"}
        form = AccountingExportForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("date_from", form.errors)


class AccountingSyncFormTest(MadeFlowTestCase):
    """Tests voor AccountingSyncForm."""

    def test_valid(self) -> None:
        data = {"period": "month", "offset": "1"}
        form = AccountingSyncForm(data, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["period"], "month")
        self.assertEqual(form.cleaned_data["offset"], 1)

    def test_valid_empty(self) -> None:
        """Beide velden optioneel."""
        form = AccountingSyncForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_offset_not_int(self) -> None:
        data = {"period": "week", "offset": "abc"}
        form = AccountingSyncForm(data, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("offset", form.errors)


class AutoBookInvoicesFormTest(MadeFlowTestCase):
    """Tests voor AutoBookInvoicesForm (toggle facturen automatisch open boeken)."""

    def test_valid_checked_coerces_to_true(self) -> None:
        form = AutoBookInvoicesForm({"auto_book_invoices": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["auto_book_invoices"], True)

    def test_valid_absent_coerces_to_false(self) -> None:
        """Uitgevinkte toggle -> veld afwezig -> False (required=False)."""
        form = AutoBookInvoicesForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["auto_book_invoices"], False)

    def test_explicit_false_value(self) -> None:
        form = AutoBookInvoicesForm({"auto_book_invoices": "false"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIs(form.cleaned_data["auto_book_invoices"], False)


class MoneybirdWebhookFormTest(MadeFlowTestCase):
    """Tests voor MoneybirdWebhookForm (geparste JSON-body van paid-webhook)."""

    def _valid_payload(self) -> dict[str, str]:
        return {
            "administration_id": "admin-1",
            "webhook_token": "secret-token",
            "entity_id": "inv-555",
            "entity_type": "SalesInvoice",
            "action": "sales_invoice_state_changed_to_paid",
        }

    def test_valid(self) -> None:
        form = MoneybirdWebhookForm(self._valid_payload())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["administration_id"], "admin-1")
        self.assertEqual(form.cleaned_data["entity_id"], "inv-555")
        self.assertEqual(form.cleaned_data["action"], "sales_invoice_state_changed_to_paid")

    def test_invalid_missing_token(self) -> None:
        payload = self._valid_payload()
        del payload["webhook_token"]
        form = MoneybirdWebhookForm(payload)
        self.assertFalse(form.is_valid())
        self.assertIn("webhook_token", form.errors)

    def test_invalid_missing_entity_id(self) -> None:
        payload = self._valid_payload()
        del payload["entity_id"]
        form = MoneybirdWebhookForm(payload)
        self.assertFalse(form.is_valid())
        self.assertIn("entity_id", form.errors)


class BatchPackingSlipFormTest(MadeFlowTestCase):
    """Tests voor BatchPackingSlipForm."""

    def test_valid(self) -> None:
        qd = QueryDict(mutable=True)
        qd.setlist("selected_orders", ["1", "2"])
        qd["format"] = "pdf"
        qd["action"] = "download"
        form = BatchPackingSlipForm(qd, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["selected_orders"], [1, 2])
        self.assertEqual(form.cleaned_data["format"], "pdf")

    def test_invalid_no_orders(self) -> None:
        qd = QueryDict(mutable=True)
        qd["format"] = "pdf"
        form = BatchPackingSlipForm(qd, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_invalid_non_numeric_ids(self) -> None:
        qd = QueryDict(mutable=True)
        qd.setlist("selected_orders", ["abc"])
        form = BatchPackingSlipForm(qd, tenant=self.tenant)
        self.assertFalse(form.is_valid())


# ---------------------------------------------------------------------------
# Settings forms (verhuisd vanuit core/forms.py in Tier 2.9.4)
# ---------------------------------------------------------------------------


class ShippingFeeFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = ShippingFeeForm({"shipping_fee_amount": "4,95"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["shipping_fee_amount"], Decimal("4.95"))

    def test_invalid_negative(self) -> None:
        form = ShippingFeeForm({"shipping_fee_amount": "-1"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class LocatieFormTests(MadeFlowTestCase):
    def test_valid_with_location_id(self) -> None:
        form = LocatieForm(
            {"location_id": "12", "name": "Filiaal Noord", "type": "shop"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["location_id"], 12)

    def test_valid_without_location_id(self) -> None:
        form = LocatieForm({"name": "Nieuwe", "type": "shop"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data.get("location_id"))

    @staticmethod
    def _image(size_px: int = 10, fmt: str = "PNG") -> Any:
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (size_px, size_px), color="blue").save(buf, format=fmt)
        return SimpleUploadedFile(f"loc.{fmt.lower()}", buf.getvalue(), content_type="image/png")

    def test_valid_image_upload(self) -> None:
        # image als ImageField: Pillow valideert server-side (fail-closed).
        form = LocatieForm(
            {"name": "Filiaal", "type": "shop"}, {"image": self._image()}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_non_image_rejected(self) -> None:
        from django.core.files.uploadedfile import SimpleUploadedFile

        fake = SimpleUploadedFile("loc.png", b"geen plaatje", content_type="image/png")
        form = LocatieForm({"name": "Filiaal", "type": "shop"}, {"image": fake}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_oversized_image_rejected(self) -> None:
        big = self._image(size_px=1500, fmt="BMP")
        form = LocatieForm({"name": "Filiaal", "type": "shop"}, {"image": big}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Maximaal 5 MB", str(form.errors["image"]))


class LocatieDeleteFormTests(MadeFlowTestCase):
    def test_valid_integer_location_id(self) -> None:
        form = LocatieDeleteForm({"location_id": "3"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["location_id"], 3)

    def test_invalid_missing_location_id(self) -> None:
        form = LocatieDeleteForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("location_id", form.errors)


class OAuthCallbackFormTest(MadeFlowTestCase):
    """Tests voor OAuthCallbackForm (boekhoud-OAuth-callback, eenmalig nonce).

    De Form resolvet de tenant uit een eenmalig, serverside opgeslagen nonce
    (zie ``store_oauth_state``/``consume_oauth_state``), niet uit de host.
    Fail-closed bij een onbekend/verlopen/al-gebruikt nonce of een onbekende
    tenant-pk. ``clean_state`` consumeert het nonce (single-use).
    """

    def test_valid_state(self) -> None:
        state = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)
        form = OAuthCallbackForm({"code": "auth-code-123", "state": state})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["code"], "auth-code-123")
        self.assertEqual(form.cleaned_data["tenant"], self.tenant)
        self.assertEqual(form.cleaned_data["provider"], "moneybird")

    def test_invalid_unknown_nonce(self) -> None:
        """Een nonce dat niet (meer) in de cache staat, faalt closed."""
        form = OAuthCallbackForm({"code": "auth-code-123", "state": "niet-bestaand-nonce"})
        self.assertFalse(form.is_valid())
        self.assertIn("state", form.errors)

    def test_invalid_unknown_tenant_pk(self) -> None:
        """Een geldig nonce dat naar een onbestaande tenant-pk wijst, faalt closed."""
        state = store_oauth_state(999999, "moneybird")
        form = OAuthCallbackForm({"code": "auth-code-123", "state": state})
        self.assertFalse(form.is_valid())
        self.assertIn("state", form.errors)

    def test_state_is_single_use(self) -> None:
        """Het nonce wordt geconsumeerd: een tweede Form met hetzelfde nonce faalt."""
        state = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)
        first = OAuthCallbackForm({"code": "auth-code-123", "state": state})
        self.assertTrue(first.is_valid(), first.errors)
        second = OAuthCallbackForm({"code": "auth-code-123", "state": state})
        self.assertFalse(second.is_valid())
        self.assertIn("state", second.errors)

    def test_invalid_missing_code(self) -> None:
        state = store_oauth_state(self.tenant.pk, "moneybird", user_id=self.user.pk)
        form = OAuthCallbackForm({"state": state})
        self.assertFalse(form.is_valid())
        self.assertIn("code", form.errors)


class InvoiceSyncStatusFilterFormTest(MadeFlowTestCase):
    """Tests voor InvoiceSyncStatusFilterForm (lijst-filter validatie)."""

    def test_valid_known_status(self) -> None:
        form = InvoiceSyncStatusFilterForm({"accounting_sync_status": "failed"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["accounting_sync_status"], "failed")

    def test_valid_empty_means_no_filter(self) -> None:
        form = InvoiceSyncStatusFilterForm({})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["accounting_sync_status"], "")

    def test_invalid_unknown_status(self) -> None:
        form = InvoiceSyncStatusFilterForm({"accounting_sync_status": "DROP"})
        self.assertFalse(form.is_valid())
        self.assertIn("accounting_sync_status", form.errors)

    def test_failed_permanent_not_a_separate_filter_value(self) -> None:
        # `failed` dekt in de view zowel failed als failed_permanent; de losse
        # technische substatus is bewust geen aparte filterwaarde meer.
        form = InvoiceSyncStatusFilterForm({"accounting_sync_status": "failed_permanent"})
        self.assertFalse(form.is_valid())
        self.assertIn("accounting_sync_status", form.errors)


class InvoiceTabFormTest(MadeFlowTestCase):
    """Tests voor InvoiceTabForm (tab-keuze validatie op de facturenlijst)."""

    def test_valid_known_tab(self) -> None:
        form = InvoiceTabForm({"tab": "niet_verstuurd"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tab"], "niet_verstuurd")

    def test_valid_empty_means_alle(self) -> None:
        form = InvoiceTabForm({})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tab"], "")

    def test_invalid_unknown_tab(self) -> None:
        form = InvoiceTabForm({"tab": "DROP"})
        self.assertFalse(form.is_valid())
        self.assertIn("tab", form.errors)
