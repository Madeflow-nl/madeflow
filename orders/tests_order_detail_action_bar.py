"""Tests voor de centrale action-bar op order-detail (COMMIT_4).

Borgt:
- Drie primary acties (Opslaan, +Product, Splitsen) zichtbaar.
- Context-aware status-knop toont de juiste 'volgende stap':
  pending → Verwerken, processing+pickup → Klaar voor afhaal,
  processing+delivery → Klaar voor verzending, ready_pickup → Voltooien.
- "Automatisch herhalen" niet meer in page-header.
- Meer▾-dropdown bevat Pakbon, Factuur, Annuleren-items.
- Sticky-save container bestaat in DOM (zichtbaarheid via Alpine x-show).
- De drie oude knoppen in bestelregels-card-header zijn weg.
- Split-parent/-child verbergen de Splitsen-knop.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, OrderStatusLog, PickupLocation
from products.models import Product


class ActionBarTestBase(TestCase):
    """Setup met een staff_level >= 40 user en helper voor order-aanmaak."""

    def setUp(self) -> None:
        # Deterministische cache-staat (mirror MadeFlowTestCase/QueryBaselineTests):
        # de zijbalk-tellers worden sinds COMMIT_3 per tenant gecachet (60s TTL) en
        # de TenantRoutingMiddleware houdt een domain-map warm. Zonder reset lekken
        # die tussen test-methodes en wordt de query-budget-meting volgorde-
        # afhankelijk. Leeg beide; BrandKit pre-warmen we hieronder (na self.tenant).
        from core.middleware import TenantRoutingMiddleware

        cache.clear()
        TenantRoutingMiddleware.invalidate_cache()
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        # Pre-warm BrandKit (mirror QueryBaselineTests): zonder dit triggert de
        # eerste gemeten request een get_or_create-INSERT die op prod niet gebeurt
        # (de BrandKit bestaat daar al), wat de query-budget-meting opblaast.
        from branding.models import BrandKit

        BrandKit.load(self.tenant)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
            # Vooraf betaald: de gewone bestelling. Zonder betaalwijze telt hij als
            # "niet betaald" en toont de pagina de afrekenkeuze.
            "payment_method": "mollie",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order, product=self.product, quantity=1, unit_price=Decimal("25.00")
        )
        return order

    def _get_html(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class LayoutShellTests(ActionBarTestBase):
    """R6 (vervangt R1): klantprofiel-stijl shell met tabs.

    R1's twee-kolom layout met sticky sidebar is verwijderd. Cards
    stapelen verticaal binnen tab-bodies. Diepere shell-checks in
    `orders/tests_order_detail_klantstijl.py`. Hier alleen include-
    rendering verifiëren binnen de juiste tab.
    """

    def test_info_card_has_customer_data(self) -> None:
        """R7: customer-data zit in de gecombineerde info-card."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        overzicht_start = html.find('data-tab="overzicht"')
        info_card_pos = html.find("order-detail-info-card")
        self.assertGreater(overzicht_start, 0)
        self.assertGreater(info_card_pos, overzicht_start)
        self.assertIn("Test Klant", html)

    def test_info_card_has_pickup_data(self) -> None:
        """R7 + COMMIT_5: afhaalgegevens in info-card; fulfilment-bewuste sectiekop."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        info_card_pos = html.find("order-detail-info-card")
        self.assertGreater(info_card_pos, 0)
        # COMMIT_5: sectie "Levering" met expliciete Wijze + Afhaaldatum
        self.assertIn(">Levering<", html)
        self.assertIn("Afhalen", html)
        self.assertIn("Afhaaldatum", html)

    def test_payment_card_in_overzicht_tab(self) -> None:
        """R7: betaling + prijsopbouw gecombineerd in één card."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        overzicht_start = html.find('data-tab="overzicht"')
        payment_pos = html.find("order-detail-payment-card")
        self.assertGreater(overzicht_start, 0)
        self.assertGreater(payment_pos, overzicht_start)
        # Totaal-regel uit prijsopbouw zit erin
        self.assertIn("Totaal (incl. BTW)", html)

    def test_split_banners_above_tabs(self) -> None:
        """Split-banners renderen boven de tabs-nav (op page-niveau)."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Tabs zitten in <nav class="tabs">
        tabs_pos = html.find('class="tabs"')
        self.assertGreater(tabs_pos, 0)

    def test_opmerkingen_extracted_to_remarks_include(self) -> None:
        """Opmerkingen-edit-blok zit in _order_remarks.html (bestelregels-tab)."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("order-detail-remarks-card", html)
        # remarks-textarea is uniek voor _order_remarks.html; mag maar 1x voorkomen
        self.assertEqual(html.count('id="remarks-textarea"'), 1)


class ActionBarPrimaryActionsTests(ActionBarTestBase):
    def test_action_bar_has_edit_labels(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Kop-toolbar bestaat (COMMIT_2: action-bar verhuisd naar de toolbar)
        self.assertIn("order-detail-toolbar", html)
        # Edit-acties (+ Product staat zowel in de toolbar als onder de regels)
        self.assertIn(">Opslaan<", html)
        self.assertIn(">+ Product</button>", html)
        self.assertIn(">Splitsen<", html)
        # Meer-dropdown (Automatisch herhalen verhuisd hierheen in variant C)
        self.assertIn("Meer ▾", html)
        self.assertIn("Automatisch herhalen", html)

    def test_old_card_header_buttons_removed(self) -> None:
        """De oude '+ Toevoegen', 'Opslaan', 'Splits' in card-header zijn weg."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("+ Toevoegen", html)
        self.assertNotIn(">Splits<", html)  # Specifiek de korte 'Splits' (vs 'Splitsen')
        # Card-header staat er nog wel als simpele span
        self.assertIn(">Bestelregels<", html)

    def test_automatisch_herhalen_not_in_page_header(self) -> None:
        """De page-header bevat geen recurring-modal x-data meer."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Page-header (h1.page-title) staat los van het action-bar x-data
        before_root = html.split('id="order-detail-root"')[0]
        self.assertNotIn("recurringCreate(", before_root)
        self.assertNotIn("Automatisch herhalen", before_root)


class StatusTrackTemplateTests(ActionBarTestBase):
    """R2: verticale status-track in sidebar (vervangt status-banner)."""

    def test_status_track_renders_in_sidebar(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        side_col_start = html.find("order-detail-side-col")
        track_pos = html.find("status-track-card")
        self.assertGreater(track_pos, side_col_start)
        # Oude banner-class is weg
        self.assertNotIn("order-detail-status-banner", html)

    def test_status_track_has_andere_status_button(self) -> None:
        """R2.2: directe knop opent modal, geen chevron-scroll."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("Andere status…", html)
        self.assertIn("$dispatch('status-modal-open')", html)
        # Oude chevron-link is weg
        self.assertNotIn("Andere status ▾", html)

    def test_cancel_action_in_toolbar(self) -> None:
        """COMMIT_2: annuleren zit in de kop-toolbar, niet meer in de status-track-footer."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Cancel-actie aanwezig via dispatch (in de toolbar)
        self.assertIn("@click=\"$dispatch('cancel-modal-open')\"", html)
        self.assertIn(">Annuleren<", html)
        # De oude status-track-footer is verwijderd
        self.assertNotIn("status-track__actions", html)
        # In de Meer-dropdown staat geen annuleer-item
        meer_pos = html.find("order-detail-dropdown__menu")
        meer_section = html[meer_pos : meer_pos + 2000] if meer_pos > 0 else ""
        self.assertNotIn("Bestelling annuleren", meer_section)
        self.assertNotIn("Andere statuswijziging", meer_section)

    def test_status_change_modal_present(self) -> None:
        """R2.2: nieuwe modal voor status-change met direct-knoppen."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("status-change-modal", html)
        self.assertIn("@status-modal-open.window", html)
        # Knop voor ready_pickup verschijnt in modal
        self.assertIn('value="ready_pickup"', html)
        # Hint-tekst aanwezig
        self.assertIn("klant kan komen ophalen", html)

    def test_old_status_details_block_removed(self) -> None:
        """R2.2: oude details/dropdown in _order_info_card.html is weg."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("order-detail-status-details", html)
        self.assertNotIn("Andere statuswijziging…", html)

    def test_status_track_processing_pickup_shows_ready_pickup(self) -> None:
        order = self._create_order(status="processing", fulfilment_type="pickup")
        html = self._get_html(order)
        # Eerste twee stappen done/current, ready_pickup is upcoming met form
        self.assertIn("status-track__step status-track__step--done", html)
        self.assertIn("status-track__step status-track__step--current", html)
        self.assertIn("status-track__step status-track__step--upcoming", html)
        self.assertIn('value="ready_pickup"', html)
        # Klaar-voor-afhaal label aanwezig
        self.assertIn("Klaar voor afhaal", html)

    def test_status_track_processing_delivery_shows_ready_shipping(self) -> None:
        order = self._create_order(status="processing", fulfilment_type="delivery")
        html = self._get_html(order)
        self.assertIn('value="ready_shipping"', html)
        self.assertIn("Klaar voor verzending", html)

    def test_status_track_pending_first_step_current(self) -> None:
        order = self._create_order(status="pending", payment_method="cod")
        html = self._get_html(order)
        self.assertIn("status-track-card", html)
        # processing is upcoming
        self.assertIn('value="processing"', html)

    def test_status_track_completed_all_done_no_upcoming_button(self) -> None:
        order = self._create_order(status="completed")
        html = self._get_html(order)
        self.assertIn("status-track-card", html)
        # Geen status-track-form (geen upcoming met url)
        self.assertNotIn("status-track__form", html)

    def test_status_track_cancelled_has_terminal_red_class(self) -> None:
        order = self._create_order(status="cancelled")
        html = self._get_html(order)
        self.assertIn("status-track-card", html)
        self.assertIn("is-terminal-red", html)

    def test_status_track_cancelled_shows_red_step_with_reason(self) -> None:
        order = self._create_order(status="cancelled")
        OrderStatusLog.objects.create(
            order=order,
            old_status="pending",
            new_status="cancelled",
            via="system",
            reason="Automatisch geannuleerd na 3 dagen zonder betaling",
        )
        html = self._get_html(order)
        self.assertIn("status-track__step--terminal-red", html)
        self.assertIn(
            '<span class="status-track__reason">Automatisch geannuleerd na 3 dagen zonder betaling</span>',
            html,
        )
        self.assertNotIn('<span class="status-track__label">In behandeling</span>', html)

    def test_status_track_submitting_alpine_state(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Alpine submittingStep state aanwezig
        self.assertIn('x-data="{ submittingStep: null }"', html)
        self.assertIn("Status doorzetten…", html)

    def test_status_track_progressive_enhancement_form_submit(self) -> None:
        """Status-track gebruikt @submit (zonder .prevent) zodat form ook
        zonder JS de POST doet."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        # Geen @submit.prevent in status-track-context
        self.assertIn('@submit="blockIfUnsaved($event) || (submittingStep =', html)
        self.assertNotIn("@submit.prevent", html)


class ActionBarMoreDropdownTests(ActionBarTestBase):
    def test_dropdown_contains_pakbon_link(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        pakbon_url = reverse("orders:packing_slip", kwargs={"order_id": order.pk})
        self.assertIn(pakbon_url, html)
        self.assertIn("Pakbon (PDF)", html)

    def test_dropdown_contains_factuur_aanmaken_for_uninvoiced(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("Factuur aanmaken", html)

    def test_dropdown_does_not_contain_annuleren_anymore(self) -> None:
        """R2.2: 'Bestelling annuleren' verhuisd van Meer-dropdown naar
        directe rode knop onder de status-track."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        meer_pos = html.find("order-detail-dropdown__menu")
        meer_section = html[meer_pos : meer_pos + 2000] if meer_pos > 0 else ""
        self.assertNotIn("Bestelling annuleren", meer_section)

    def test_old_bottom_actions_removed(self) -> None:
        """De order-detail-bottom-actions div uit _modal_cancel_order is weg."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("order-detail-bottom-actions", html)


class ActionBarStickyMobileSaveTests(ActionBarTestBase):
    def test_sticky_save_container_rendered(self) -> None:
        """Sticky-save DOM-element bestaat (zichtbaarheid via x-show)."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertIn("order-detail-sticky-save", html)
        self.assertIn("Wijzigingen niet opgeslagen", html)


class ActionBarSplitVisibilityTests(ActionBarTestBase):
    def test_split_parent_hides_splitsen_button(self) -> None:
        order = self._create_order(status="processing")
        order.is_split_parent = True
        order.save(update_fields=["is_split_parent"])
        html = self._get_html(order)
        # Splitsen-knop verdwijnt; andere primary acties blijven
        self.assertNotIn(">Splitsen<", html)
        self.assertIn(">Opslaan<", html)

    def test_split_child_hides_splitsen_button(self) -> None:
        parent = self._create_order(status="processing")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        child = self._create_order(status="processing")
        child.split_parent = parent
        child.save(update_fields=["split_parent"])
        html = self._get_html(child)
        self.assertNotIn(">Splitsen<", html)


class ActionBarStatusFormFallbackTests(ActionBarTestBase):
    def test_old_andere_statuswijziging_details_removed(self) -> None:
        """R2.2: oude <details>-fallback in info-card is volledig weg. Status-
        wijziging loopt nu via _modal_status_change.html (direct knoppen)."""
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("order-detail-status-details", html)


class HerhaalknopOpEenBezorgorderTests(ActionBarTestBase):
    """De knop "Automatisch herhalen" belooft niets wat de server weigert.

    Voor 8 sep 2026 stond hij er onvoorwaardelijk, ook op een bezorgorder die het
    aanmaakpad daarna hard weigerde.
    """

    def _bezorgorder(self) -> Order:
        return self._create_order(
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            delivery_date=timezone.localdate(),
        )

    def _verzendproduct(self) -> Product:
        from products.models import VatCategory

        vat = VatCategory.objects.filter(tenant=self.tenant).first() or VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag-bezorg", rate=Decimal("9.00")
        )
        return Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=vat,
            is_active=True,
            is_shipping_fee=True,
        )

    def _bezorgadres(self) -> None:
        from customers.models import Address

        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )

    def test_afhaalorder_houdt_de_knop(self) -> None:
        html = self._get_html(self._create_order())

        self.assertIn("Automatisch herhalen", html)

    def test_bezorgorder_met_alles_op_orde_houdt_de_knop(self) -> None:
        self._verzendproduct()
        self._bezorgadres()

        html = self._get_html(self._bezorgorder())

        self.assertIn("Automatisch herhalen", html)

    def test_bezorgorder_zonder_adres_krijgt_de_reden_in_plaats_van_de_knop(self) -> None:
        self._verzendproduct()

        html = self._get_html(self._bezorgorder())

        self.assertNotIn("Automatisch herhalen…", html)
        self.assertIn("geen bezorgadres", html)

    def test_bezorgorder_zonder_verzendkostenproduct_krijgt_de_reden(self) -> None:
        self._bezorgadres()

        html = self._get_html(self._bezorgorder())

        self.assertNotIn("Automatisch herhalen…", html)
        self.assertIn("verzendkostenproduct", html)


class SubmitFieldsNotDisabledTests(ActionBarTestBase):
    """Een veld met data mag bij submitten niet :disabled worden (E2E 13 okt).

    Alpine zet ``:disabled`` al vóór de browser de formulierdata verzamelt; een
    disabled veld gaat niet mee. Zo vielen de annuleerreden en het vinkje
    "Ook terugbetalen via Mollie" stil weg (bewezen in Chromium en WebKit).
    """

    VELD = re.compile(r"<(?:textarea|input|select)\b[^>]*>", re.S)

    def test_detail_templates_never_disable_named_fields_on_submit(self) -> None:
        detail_dir = Path(settings.BASE_DIR) / "templates" / "orders" / "detail"
        fout = []
        for template in sorted(detail_dir.glob("*.html")):
            for tag in self.VELD.findall(template.read_text()):
                if ' name="' in tag and ':disabled="submitting' in tag:
                    fout.append(f"{template.name}: {' '.join(tag.split())[:80]}")
        self.assertEqual(fout, [])

    def test_cancel_modal_switches_off_leave_warning(self) -> None:
        html = self._get_html(self._create_order(status="processing"))
        self.assertIn('@submit="hasUnsavedChanges = false; submitting = true"', html)
        self.assertIn('name="reason"', html)

    def test_status_forms_stop_on_unsaved_line_changes(self) -> None:
        """Statusknoppen en terugzetten houden tegen bij niet-opgeslagen regels.

        Zonder blokkade vroeg de browser "Pagina verlaten?" en bleef de knop bij
        "Blijf" eeuwig op "Bezig..." staan (E2E 13 okt, de eigenaar koos 14 okt voor
        de melding "Sla eerst je wijzigingen op").
        """
        html = self._get_html(self._create_order(status="ready_pickup"))
        self.assertIn('@submit="blockIfUnsaved($event) || (submitting = true)"', html)
        self.assertIn("@submit=\"blockIfUnsaved($event) || (submittingStep = 'completed')\"", html)
        self.assertIn('class="status-change-modal__form"\n', html)
        self.assertGreater(html.count('@submit="blockIfUnsaved($event)"'), 0)
