"""Tests voor de order-detail cohesie/verrijking (PLAN_ORDER_DETAIL_COHESIE).

Toevoeg-knop onder de regels (COMMIT_3), bestelregel-detail (COMMIT_4) en
info-kaart fulfilment/B2B (COMMIT_5). Hergebruikt ActionBarTestBase uit
tests_order_detail_action_bar voor de order-aanmaak-helper, zodat dit bestand
los blijft van de action-bar-tests (ADR-0001: action-bar-file onder 400 regels).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from orders.models import Invoice, OrderStatusLog
from payments.models import Payment

from .tests_order_detail_action_bar import ActionBarTestBase

# Query-budget voor de order-detail-render met statushistorie (ActionBarTestBase-
# setup). Mag NIET schalen met het aantal status-logs (actor geprefetcht in
# order_detail_query.py). Gemeten op COMMIT_8.
#
# Tijdslots-edit-flow (COMMIT_8, edit-kaart): de teruggebrachte "Afhaalgegevens
# wijzigen"-kaart itereert `pickup_locations` voor de locatie-dropdown. Die
# queryset stond al in de context maar werd door de oude read-only kaart nooit
# geevalueerd; nu kost dat 1 vaste extra query (geen N+1). Daarom 29 -> 30.
# 30 -> 31: de Wijzigingshistorie (AuditLog) op de Logs-tab voegt 1 query toe
# (order_audit_logs, actor geprefetcht - geen N+1).
# 31 -> 32: de voltooi-herinnering-sidebar-teller (count_for_tenant via
# get_sidebar_counts) draait op elke backoffice-pagina, +1 bounded count.
# 32 -> 30: COMMIT_3 brengt de zijbalk-tellers van 5 queries naar 2 (1 distinct-
# aggregate + cod-query, daarna 60s-cache). ActionBarTestBase leegt sindsdien de
# cache + pre-warmt BrandKit in setUp (zoals QueryBaselineTests), zodat deze
# meting deterministisch en prod-representatief is (geen volgorde-afhankelijke
# warme/koude cache).
# 30 -> 33: drie vaste controles op globale en tenantgebonden sessiegeneraties.
STATUS_HISTORY_QUERY_BUDGET = 33


class AddProductAndLineDetailTests(ActionBarTestBase):
    """COMMIT_3 + COMMIT_4: toevoeg-knop onder de regels en bestelregel-detail."""

    def test_add_product_button_under_lines(self) -> None:
        """COMMIT_3: toevoeg-knop staat onder de bestelregels, opent de product-modal."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("add-line", html)
        self.assertIn("+ Product toevoegen", html)
        self.assertIn("openProductModal()", html)

    def test_add_product_button_hidden_for_low_staff(self) -> None:
        """staff_level < 40 (bakker) ziet de toevoeg-knop niet."""
        baker = User.objects.create_user(
            username="bakker_laag", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=baker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        client = Client()
        client.login(username="bakker_laag", password="testpass123")
        order = self._create_order(status="processing")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        html = client.get(url).content.decode("utf-8")
        self.assertNotIn("add-line", html)

    def test_order_lines_json_has_detail_fields(self) -> None:
        """COMMIT_4: custom_text, selected_options en BTW% staan in de orderLines-JSON; tekst is geescaped."""
        order = self._create_order(status="processing")
        line = order.lines.first()
        assert line is not None
        line.custom_text = 'Gefeliciteerd "Sarah"'
        line.selected_options = [
            {"name": "Glutenvrije bodem", "price": "2.50", "price_incl": "2.73"}
        ]
        line.tax_rate = Decimal("0.09")
        line.save()
        html = self._get_html(order)
        self.assertIn("customText", html)
        self.assertIn("selectedOptions", html)
        self.assertIn("Glutenvrije bodem", html)
        self.assertIn("taxRatePct", html)
        # custom_text met quotes is geescaped (geen rauwe breakout uit de JSON-string)
        self.assertIn("\\u0022", html)
        self.assertNotIn('Gefeliciteerd "Sarah"', html)


class InfoCardCohesieTests(ActionBarTestBase):
    """COMMIT_5: fulfilment-bewuste info-kaart + B2B-velden."""

    def test_info_card_delivery_shows_bezorgdatum(self) -> None:
        """COMMIT_5: bezorgorder toont 'bezorgen' + Bezorgdatum i.p.v. Afhaaldatum."""
        order = self._create_order(
            status="processing",
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            delivery_date=timezone.localdate(),
        )
        html = self._get_html(order)
        self.assertIn("Bezorgen", html)
        self.assertIn("Bezorgdatum", html)
        self.assertNotIn("Afhaaldatum", html)

    def test_info_card_b2b_fields_conditional(self) -> None:
        """COMMIT_5: B2B-velden alleen bij een zakelijke order (billing_company)."""
        retail = self._create_order(status="processing")
        retail_html = self._get_html(retail)
        self.assertNotIn(">Zakelijk<", retail_html)

        b2b = self._create_order(
            status="processing",
            billing_company="Hotel De Brink BV",
            billing_vat_id="NL8123.45.678.B01",
        )
        b2b_html = self._get_html(b2b)
        self.assertIn(">Zakelijk<", b2b_html)
        self.assertIn("Hotel De Brink BV", b2b_html)
        self.assertIn("NL8123.45.678.B01", b2b_html)

    def test_factuur_wanted_not_created(self) -> None:
        """COMMIT_5: klant wil factuur maar er is er nog geen -> actie-signaal."""
        order = self._create_order(status="processing", wants_invoice=True)
        html = self._get_html(order)
        self.assertIn("Klant wil factuur", html)
        self.assertIn("nog niet aangemaakt", html)

    def test_factuur_sent_shows_verstuurd(self) -> None:
        """COMMIT_5: een verstuurde factuur toont 'Verstuurd'."""
        order = self._create_order(status="processing")
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-TEST-COH-001",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            line_items=[],
            sent_at=timezone.now(),
        )
        order.invoice = inv
        order.save(update_fields=["invoice"])
        html = self._get_html(order)
        self.assertIn("Verstuurd", html)


class PaymentSplitTests(ActionBarTestBase):
    """COMMIT_6: betaal-uitsplitsing (betaald + nog bij te betalen) in de betaalkaart."""

    def test_paid_and_due_rows_shown(self) -> None:
        """Online betaling met restbedrag toont 'Betaald via Mollie' + 'Nog bij te betalen'."""
        order = self._create_order(status="processing", payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("20.00"),
            status="paid",
            mollie_payment_id="tr_split_test",
        )
        html = self._get_html(order)
        self.assertIn("Betaald via Mollie", html)
        self.assertIn("Nog bij te betalen", html)

    def test_no_paid_payment_hides_rows(self) -> None:
        """Zonder online betaling geen uitsplitsing in de betaalkaart."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("Betaald via Mollie", html)


class CancellationNoteTests(ActionBarTestBase):
    """COMMIT_7: annulering/refund-notitie onder de banner."""

    def test_cancelled_order_shows_reason(self) -> None:
        """Geannuleerde order toont de notitie + de reden."""
        order = self._create_order(status="cancelled", cancellation_reason="Klant belde af, ziek")
        html = self._get_html(order)
        self.assertIn("order-detail-cancel-note", html)
        self.assertIn("Klant belde af, ziek", html)

    def test_active_order_no_cancel_note(self) -> None:
        """Actieve order toont geen annulering-notitie."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("order-detail-cancel-note", html)


class StatusHistoryTests(ActionBarTestBase):
    """COMMIT_8: statushistorie in de Logs-tab."""

    def test_history_shows_transitions_and_actor(self) -> None:
        """Historie toont oud->nieuw (labels) + de medewerker-naam."""
        actor = User.objects.create_user(
            username="medewerker_x", first_name="Bart", last_name="Bakker"
        )
        order = self._create_order(status="ready_pickup")
        OrderStatusLog.objects.create(
            order=order, old_status="pending", new_status="processing", via="webhook"
        )
        OrderStatusLog.objects.create(
            order=order,
            old_status="processing",
            new_status="ready_pickup",
            via="backoffice",
            actor=actor,
        )
        html = self._get_html(order)
        self.assertIn("Statushistorie", html)
        self.assertIn("In behandeling", html)
        self.assertIn("Klaar voor afhaal", html)
        self.assertIn("Bart Bakker", html)

    def test_history_empty_state(self) -> None:
        """Order zonder statuswijzigingen toont de lege-state."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("Nog geen statuswijzigingen", html)

    def test_history_no_n_plus_one(self) -> None:
        """Meer logs mag niet meer queries kosten (actor is geprefetcht)."""
        actor = User.objects.create_user(username="med_y", first_name="Co", last_name="Bakker")
        order = self._create_order(status="ready_pickup")
        for _ in range(5):
            OrderStatusLog.objects.create(
                order=order,
                old_status="pending",
                new_status="processing",
                via="backoffice",
                actor=actor,
            )
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        # Plafond i.p.v. exact: de order-detail-pagina heeft een ±1 proces-warming
        # (ContentType-cache via AuditLog) die niet via cache.clear te beheersen is
        # (zelfde reden als orders/tests_order_detail_ui.py). Het plafond vangt een
        # echte N+1 (5 logs -> +5 queries) en tolereert die ±1.
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(ctx),
            STATUS_HISTORY_QUERY_BUDGET,
            f"order-detail deed {len(ctx)} queries (plafond {STATUS_HISTORY_QUERY_BUDGET})",
        )


class StatusChipActionLabelTests(ActionBarTestBase):
    """Doorzet-chip in de status-track toont een actie-formulering, niet de status-naam."""

    def test_filter_maps_status_to_action(self) -> None:
        from orders.templatetags.order_tags import status_action_label

        self.assertEqual(status_action_label("completed"), "Bestelling afronden")
        self.assertEqual(status_action_label("ready_pickup"), "Klaarzetten voor afhaal")
        # onbekende/niet-gemapte status valt terug op het gewone statuslabel
        self.assertEqual(status_action_label("pending"), "Wacht op betaling")

    def test_chip_renders_action_label(self) -> None:
        """Bij een processing-order is de doorzet-chip 'Klaarzetten voor afhaal'."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("Klaarzetten voor afhaal", html)
