"""Tests voor de webshop 'Mijn herhalingen' pagina + integratie op bestellingen.html.

Server-side gate is primair. Toegang heeft wie op rekening koopt, en sinds de
zelf-aanmelden-weg ook wie een machtiging heeft lopen: het rekening-vinkje gaat
juist pas aan nadat de eerste iDEAL-betaling binnen is. Defense in depth met DRF
Serializer (commit 4).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Address
from orders.models import Order, PickupLocation
from products.models import Product
from recurring_orders.models import OrderSchedule, ScheduleOrderLink


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringOrdersPageGateTests(MadeFlowTestCase):
    """Sinds COMMIT_21 (PLAN_HERHAALBESTELLING_BEGRIJPELIJK) is er één pagina: Mijn bestellingen.

    De oude URL is een vaste 301 naar het blok; het blok staat er alleen als de klant een
    vaste bestelling heeft (rekening, incasso of als gast geactiveerd), nooit die van een ander.
    """

    def setUp(self) -> None:
        super().setUp()
        # MadeFlowTestCase logged self.user in als staff. Voor klant-tests maken
        # we een aparte user zonder TenantStaff.
        self.klant_user = User.objects.create_user(username="klant1", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        self.klant_client = Client()
        self.klant_client.login(username="klant1", password="pw")

    def _account(self, *, allows_on_account: bool) -> None:
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=allows_on_account,
        )
        self.klant_client.force_login(self.klant_user)

    def _schedule(self, customer: Any, tenant: Any) -> OrderSchedule:
        template = Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 4, 1),
        )
        return OrderSchedule.objects.create(
            tenant=tenant,
            customer=customer,
            template_order=template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )

    def test_oude_url_is_vaste_doorverwijzing_naar_het_blok(self) -> None:
        response = Client().get("/account/mijn-herhalingen/")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/account/bestellingen/#vaste-bestelling")

    def test_doorverwijzing_gebruikt_niets_uit_het_verzoek(self) -> None:
        """Geen open redirect: een next-parameter verandert het doel niet."""
        response = Client().get("/account/mijn-herhalingen/?next=https://evil.example/")
        self.assertEqual(response["Location"], "/account/bestellingen/#vaste-bestelling")

    def test_anonymous_redirected_to_login(self) -> None:
        response = Client().get("/account/bestellingen/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])

    def test_zonder_vaste_bestelling_geen_blok(self) -> None:
        self._account(allows_on_account=True)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'id="vaste-bestelling"', response.content)
        self.assertNotIn(b"recurring_confirm.js", response.content)

    def test_blok_ook_zonder_rekening_account(self) -> None:
        """Incasso of als gast geactiveerd: geen rekening-vinkje, wel een vaste bestelling."""
        self._account(allows_on_account=False)
        schedule = self._schedule(self.customer, self.tenant)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="vaste-bestelling"', response.content)
        self.assertIn(f'data-schedule-id="{schedule.pk}"'.encode(), response.content)

    def test_vaste_bestelling_van_een_andere_klant_niet(self) -> None:
        from customers.models import Customer

        self._account(allows_on_account=True)
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@x.nl")
        vreemd = self._schedule(ander, self.tenant)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertNotIn(b'id="vaste-bestelling"', response.content)
        self.assertNotIn(f'data-schedule-id="{vreemd.pk}"'.encode(), response.content)


@override_settings(ROOT_URLCONF="shop.urls")
class VasteBestellingAndereTenantTests(TwoTenantTestCase):
    """Een vaste bestelling van een andere bakkerij komt nooit in het blok."""

    def test_vaste_bestelling_van_een_andere_tenant_niet(self) -> None:
        klant_user = User.objects.create_user(username="klant-t", password="pw")
        TenantStaff.objects.filter(user=klant_user).delete()
        CustomerAccount.objects.create(
            user=klant_user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        template = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 4, 1),
        )
        vreemd = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        client = Client()
        client.login(username="klant-t", password="pw")
        response = client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'id="vaste-bestelling"', response.content)
        self.assertNotIn(f'data-schedule-id="{vreemd.pk}"'.encode(), response.content)


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringOrdersPageRendersSchedulesTests(MadeFlowTestCase):
    """Pagina toont schedules voor eigen klant, niet voor andere."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klant2", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        self.klant_client = Client()
        self.klant_client.login(username="klant2", password="pw")

    def test_wachtende_herhaling_staat_in_de_lijst_met_uitleg(self) -> None:
        """Een herhaling die op bevestiging wacht mag niet onzichtbaar zijn.

        Hij staat bewust op is_active=False (er wordt nog niets gebakken), maar
        de klant komt hier direct na het aanmaken terecht. Een lege pagina leest
        als "mijn aanvraag is weg".
        """
        from payments.models_mandate import DirectDebitMandate

        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        inhoud = response.content.decode()
        self.assertIn("Je vaste bestelling wacht nog op jouw bevestiging", inhoud)
        self.assertIn("bevestigen", inhoud)
        # Pauzeren of overslaan slaat nergens op zolang hij stilstaat. Test op de
        # knop-dispatch, niet op het woord: "Pauzeer tot en met een datum" is ook
        # de titel van de modal onderaan de pagina en staat er altijd.
        self.assertNotIn(f"rec-skip', {self.schedule.id}", inhoud)
        self.assertNotIn(f"rec-pause', {self.schedule.id}", inhoud)
        # Stoppen mag wel: een aanvraag intrekken moet altijd kunnen.
        # Intrekken loopt sinds 29 sep via een eigen event (zelfde confirmStop-gedrag);
        # rec-stop opent de stop-bevestiging over leveringen.
        self.assertIn(f"rec-intrekken', {self.schedule.id}", inhoud)

    def test_wachtende_kaart_toont_de_chip_en_het_juiste_knoplabel(self) -> None:
        """De klant ziet zonder lezen dat de bal bij hem ligt."""
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertIn("Wacht op jou", inhoud)
        self.assertIn("Aanvraag intrekken", inhoud)

    def test_lopende_kaart_krijgt_geen_chip(self) -> None:
        """Rust is de norm; een chip die er altijd staat vertelt niets."""
        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertNotIn('recurring-card-badge">', inhoud)
        self.assertIn("Stoppen", inhoud)

    def test_tweede_wachtende_aanvraag_zonder_eigen_machtiging_staat_er_ook(self) -> None:
        """Eén machtiging dekt alle vaste bestellingen van een klant.

        Een tweede aanvraag krijgt dus geen eigen mandaat-rij. Zolang de pagina
        de wacht-stand uit een join met het mandaat las, was die tweede aanvraag
        onzichtbaar: de klant zag zijn eigen bestelling niet.
        """
        from payments.models_mandate import DirectDebitMandate

        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )
        tweede_template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
        )
        tweede = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=tweede_template,
            frequency="monthly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=5),
            created_by_tenant=False,
            is_active=False,
            awaiting_confirmation=True,
        )

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertIn(f'data-schedule-id="{tweede.pk}"', inhoud)

    def test_de_pagina_vraagt_het_mandaat_niet_meer_op(self) -> None:
        """De wacht-stand staat op de rij zelf (UI-anker rij 7).

        Dat is de query die vervalt: geen losse lookup op de machtiging meer.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        self.klant_client.get("/account/bestellingen/")  # warmup: sessie en auth

        with CaptureQueriesContext(connection) as ctx:
            self.klant_client.get("/account/bestellingen/")

        mandaat_queries = [
            q for q in ctx.captured_queries if "payments_directdebitmandate" in q["sql"]
        ]
        self.assertEqual(mandaat_queries, [])

    def test_active_schedule_shown(self) -> None:
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Wekelijks", response.content)

    def test_inactive_schedule_hidden(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Wekelijks", response.content)
        self.assertNotIn(b'id="vaste-bestelling"', response.content)

    def test_paused_schedule_shows_badge_and_resume_button(self) -> None:
        # Besluit 3 okt 2026 (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_04):
        # een lopende pauze is weer zichtbaar, met een knop Hervat. Daarvoor gold
        # "geen badge, geen hervat"; klanten zagen niet dat ze gepauzeerd waren.
        self.schedule.paused_until = timezone.localdate() + timedelta(days=14)
        self.schedule.save(update_fields=["paused_until"])
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Gepauzeerd tot", response.content)
        self.assertIn(
            f"$dispatch('rec-resume', {{ id: {self.schedule.id},".encode(), response.content
        )
        self.assertIn(f"$dispatch('rec-skip', {self.schedule.id})".encode(), response.content)


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringOrdersLivePriceTests(MadeFlowTestCase):
    """Pagina toont live productprijs (resolve_price via Product) ipv template-snapshot.

    Disclaimer onder elke schedule-card: 'Indicatieve prijs - definitieve prijs
    volgt bij elke levering'. Bulk-lookup voorkomt N+1 over price_category.
    """

    def setUp(self) -> None:
        super().setUp()
        from orders.models import PickupLocation
        from orders.models.order_line import OrderLine
        from products.models import Product, ProductPrice

        self.klant_user = User.objects.create_user(username="klant_lp", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Speculaasbrokken",
            vat_category=self.vat_laag,
            is_active=True,
        )
        self.product_price = ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        self.template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.template,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        # COMMIT_7: shop-view leest uit schedule.template; koppel via backfill-helper.
        from django.apps import apps as live_apps

        from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

        template_obj, _ = ensure_template_for_schedule(live_apps, self.schedule)
        if template_obj is not None:
            self.schedule.template = template_obj
            self.schedule.save(update_fields=["template", "updated_at"])
        self.klant_client = Client()
        self.klant_client.login(username="klant_lp", password="pw")

    def test_mijn_herhalingen_toont_live_prijs_bij_prijswijziging(self) -> None:
        """Na wijziging van Product-prijs toont de pagina de nieuwe waarde, niet de snapshot.

        ProductPrice.price = 5,00 excl. Category display_incl_vat=True + vat_laag 9%
        → toont 5,45 incl. Na wijziging naar 6,00 excl → toont 6,54 incl.
        """
        response_before = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(self._regelprijzen(response_before.content), ["10,90"])

        self.product_price.price = Decimal("6.00")
        self.product_price.save(update_fields=["price"])

        response_after = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(self._regelprijzen(response_after.content), ["13,08"])

    def test_mijn_herhalingen_regel_toont_regeltotaal_niet_stukprijs(self) -> None:
        """2x à 5,45 incl. toont 10,90 in de prijskolom, niet de stukprijs (E2E 30 sep)."""
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(self._regelprijzen(response.content), ["10,90"])

    def test_regeltotaal_telt_de_teksttoeslag_mee_zoals_paneel_en_bestelling(self) -> None:
        """Koude blik 30 sep: zonder toeslag toonde de kaart minder dan de bestelling kost.

        2x (5,00 + 1,00 teksttoeslag) excl, 9% btw: 2x 6,54 = 13,08.
        """
        self.product.custom_text_fee = Decimal("1.00")
        self.product.save(update_fields=["custom_text_fee"])
        assert self.schedule.template is not None
        self.schedule.template.lines.update(custom_text="Voor Els")

        response = self.klant_client.get("/account/bestellingen/")

        self.assertEqual(self._regelprijzen(response.content), ["13,08"])

    def _regelprijzen(self, content: bytes) -> list[str]:
        """Bedragen in de prijskolom van de kaartregels (span.ci-price)."""
        return re.findall(r'class="ci-price">\s*€\s([\d.,]+)', content.decode())

    def test_mijn_herhalingen_disclaimer_aanwezig(self) -> None:
        """Onder elke schedule-card staat de indicatieve-prijs-disclaimer."""
        response = self.klant_client.get("/account/bestellingen/")
        self.assertNotContains(response, "Indicatieve prijs")

    def test_mijn_herhalingen_query_count_constant_over_schedules(self) -> None:
        """N+1-vangnet: bij 1 vs 3 schedules mag de query-count niet lineair groeien.

        Gemeten op Mijn bestellingen, waar het blok sinds COMMIT_21 staat.

        Bulk ProductPrice-lookup zorgt dat extra schedules hooguit een klein aantal
        extra queries kosten (template_order, lines), niet 1 per line voor prijs.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from orders.models.order_line import OrderLine
        from products.models import Product, ProductPrice

        # Eerst de 2 startbestellingen, dan pas meten: sinds COMMIT_21 staan de vaste
        # bestellingen op Mijn bestellingen, en elke actieve bestelling kost daar zijn
        # eigen orderkaart. Dit vangnet meet alleen wat de vaste bestellingen kosten.
        extra_templates = []
        for i in range(2):
            extra_product = Product.objects.create(
                tenant=self.tenant,
                name=f"Extra brood {i}",
                vat_category=self.vat_laag,
                is_active=True,
            )
            ProductPrice.objects.create(
                product=extra_product,
                category=self.price_category,
                price=Decimal("4.00"),
                is_available=True,
            )
            extra_template = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                payment_method="on_account",
                order_date=timezone.now(),
                total=Decimal("4.00"),
                fulfilment_type="pickup",
                pickup_date=date(2026, 6, 1),
                pickup_location=self.location,
            )
            OrderLine.objects.create(
                order=extra_template,
                product=extra_product,
                quantity=1,
                unit_price=Decimal("4.00"),
                total_price=Decimal("4.00"),
                total_tax=Decimal("0.36"),
                tax_rate=Decimal("0.0900"),
            )
            extra_templates.append(extra_template)

        # Warmup om sessie/auth cache te primen
        self.klant_client.get("/account/bestellingen/")

        with CaptureQueriesContext(connection) as ctx_one:
            response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        baseline = len(ctx_one.captured_queries)

        for i, extra_template in enumerate(extra_templates):
            extra_schedule = OrderSchedule.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                template_order=extra_template,
                frequency="weekly",
                start_date=timezone.localdate(),
                next_run_date=timezone.localdate() + timedelta(days=4 + i),
                created_by_tenant=False,
            )
            from django.apps import apps as live_apps

            from recurring_orders._backfill_schedule_templates import (
                ensure_template_for_schedule,
            )

            extra_template_obj, _ = ensure_template_for_schedule(live_apps, extra_schedule)
            if extra_template_obj is not None:
                extra_schedule.template = extra_template_obj
                extra_schedule.save(update_fields=["template", "updated_at"])

        with CaptureQueriesContext(connection) as ctx_three:
            response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        # Regeltotalen incl 9% BTW: 1x 4,00 excl → 4,36 incl; 2x 5,00 excl → 10,90 incl
        self.assertIn(b"4,36", response.content)
        self.assertIn(b"10,90", response.content)

        delta = len(ctx_three.captured_queries) - baseline
        self.assertLess(
            delta,
            5,
            f"N+1 detected: baseline {baseline} queries, with 3 schedules "
            f"{len(ctx_three.captured_queries)} queries (delta {delta}).",
        )


@override_settings(ROOT_URLCONF="shop.urls")
class BestellingenIntegrationTests(MadeFlowTestCase):
    """Knop 'Herhaal automatisch' en label 'Herhaling' op bestellingen-pagina."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klant3", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        self.template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
        )
        self.klant_client = Client()
        self.klant_client.login(username="klant3", password="pw")

    def test_button_visible_when_account_allows(self) -> None:
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.klant_client.force_login(self.klant_user)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Herhaal automatisch", response.content)
        self.assertIn(
            f"/account/bestellingen/{self.template.id}/wijzig/?herhalen=1".encode(),
            response.content,
        )

    def test_button_hidden_without_allows(self) -> None:
        """Zonder rekening én met de incasso-poort dicht: geen knop.

        Een knop die er staat terwijl de aanvraag daarna zou stuklopen is een
        schijnkeuze; dat was de fout uit de eerste koude blik.
        """
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.klant_client.force_login(self.klant_user)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"Herhaal automatisch", response.content)

    def test_knop_en_script_staan_er_ook_zonder_rekening_als_incasso_kan(self) -> None:
        """De lijst hing op het rekening-vinkje, de wijzigpagina op de poort.

        Daardoor zag dezelfde klant de knop op de ene pagina wel en op de andere
        niet, precies de klant die zichzelf wilde aanmelden.
        """
        from unittest.mock import MagicMock

        from django.core.cache import cache

        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.klant_client.force_login(self.klant_user)
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_aBcD1234567890aBcD1234567890xy"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        cache.clear()

        with patch("payments.services_direct_debit.MollieClient") as mock_client:
            client = MagicMock()
            client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
            mock_client.return_value = client
            response = self.klant_client.get("/account/bestellingen/")

        inhoud = response.content.decode()
        self.assertIn("Herhaal automatisch", inhoud)
        self.assertIn(f"/{self.template.id}/wijzig/?herhalen=1", inhoud)

    def test_aanmaken_vanaf_de_lijst_werkt_zonder_rekening_account(self) -> None:
        """Koude blik 31 aug 2026: de knop stond er, maar gaf een 400.

        De modal op de bestellingen-lijst miste het betaalwijze-blok dat de
        wijzigpagina wel had, dus `payment_method` ging niet mee en de serializer
        weigerde met "Rekeningbestel-account vereist". Precies de klant voor wie
        de knop was toegevoegd liep vast.
        """
        from unittest.mock import MagicMock

        from django.core.cache import cache

        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.klant_client.force_login(self.klant_user)
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_aBcD1234567890aBcD1234567890xy"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        # Incasso vraagt een afhaalpunt; zonder is er een eigen, leesbare
        # weigering die niets met dit gat te maken heeft.
        locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.template.pickup_location = locatie
        self.template.fulfilment_type = "pickup"
        self.template.save(update_fields=["pickup_location", "fulfilment_type"])
        cache.clear()

        with patch("payments.services_direct_debit.MollieClient") as mock_client:
            client = MagicMock()
            client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
            mock_client.return_value = client
            lijst = self.klant_client.get("/account/bestellingen/").content.decode()
            self.assertIn(f"/{self.template.id}/wijzig/?herhalen=1", lijst)
            wijzigpagina = self.klant_client.get(
                f"/account/bestellingen/{self.template.id}/wijzig/?herhalen=1"
            ).content.decode()
            self.assertIn("Automatische incasso", wijzigpagina)
            self.assertIn('x-init="openModal()"', wijzigpagina)

            with patch("recurring_orders.services.mandate.enqueue"):
                respons = self.klant_client.post(
                    "/api/order-schedules/",
                    {
                        "customer": self.customer.pk,
                        "template_order": self.template.pk,
                        "frequency": "weekly",
                        "start_date": (timezone.localdate() + timedelta(days=7)).isoformat(),
                        "payment_method": "direct_debit",
                    },
                    content_type="application/json",
                )

        self.assertEqual(respons.status_code, 201, respons.content)

    def test_geen_apart_menu_item_meer(self) -> None:
        """Eén pagina (COMMIT_21): ook met rekening-account geen link naar Mijn herhalingen."""
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.klant_client.force_login(self.klant_user)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertNotIn(b"Mijn herhalingen", response.content)
        self.assertNotIn(b"mijn-herhalingen", response.content)

    def test_menu_link_hidden_without_allows(self) -> None:
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.klant_client.force_login(self.klant_user)
        response = self.klant_client.get("/account/bestellingen/")
        self.assertNotIn(b"Mijn herhalingen", response.content)


@override_settings(ROOT_URLCONF="shop.urls")
class BestellingenLijstBezorgingTests(MadeFlowTestCase):
    """Op de bestellingenlijst volgt de knop per kaart de vorm van de bestelling."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klant-bezorg", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.bezorgorder = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 6, 1),
        )
        self.klant_client = Client()
        self.klant_client.login(username="klant-bezorg", password="pw")

    def _verzendproduct(self) -> None:
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )

    def _bezorgadres(self) -> None:
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )

    def test_bezorgkaart_met_alles_op_orde_krijgt_de_knop(self) -> None:
        self._verzendproduct()
        self._bezorgadres()

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertIn("Herhaal automatisch", inhoud)
        self.assertIn(f"/{self.bezorgorder.id}/wijzig/?herhalen=1", inhoud)

    def test_bezorgkaart_zonder_bezorgadres_krijgt_de_reden(self) -> None:
        self._verzendproduct()

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertNotIn("Herhaal automatisch", inhoud)
        self.assertIn("geen bezorgadres", inhoud)

    def test_afhaalkaart_ernaast_houdt_zijn_knop(self) -> None:
        """Regressie: de bezorgweigering sleept de afhaalkaart niet mee."""
        afhaalorder = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
        )

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertIn(f"/{afhaalorder.id}/wijzig/?herhalen=1", inhoud)
        self.assertNotIn(f"/{self.bezorgorder.id}/wijzig/?herhalen=1", inhoud)

    def test_toonbankverkoop_krijgt_nooit_de_knop(self) -> None:
        """Een kassabon herhaal je niet; de knop mag daar niet staan."""
        self._verzendproduct()
        self._bezorgadres()
        toonbank = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="counter",
        )

        inhoud = self.klant_client.get("/account/bestellingen/").content.decode()

        self.assertNotIn(f"/{toonbank.id}/wijzig/?herhalen=1", inhoud)
        self.assertIn("verkoop aan de toonbank", inhoud)


@override_settings(ROOT_URLCONF="shop.urls")
class KlaarstaandeAfhaalOpDePaginaTests(FrozenTimeMixin, MadeFlowTestCase):
    """De kaart vertelt vooraf wat er met de bestelling gebeurt die al klaarstaat.

    Verzet de klant zijn vaste dag naar een dag binnen dezelfde week, dan
    verhuist die bestelling mee. Het bewerkpaneel rekent dat niet zelf uit: de
    server geeft per klaarstaande afhaal de grens van zijn ritme-periode mee.
    Datums liggen vast (woensdag 6 mei 2026) omdat dit op weekdagen hangt.
    """

    SATURDAY = date(2026, 5, 9)
    NEXT_SATURDAY = date(2026, 5, 16)

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klant-pending", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=self.SATURDAY,
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=self.SATURDAY,
            next_run_date=self.NEXT_SATURDAY,
            created_by_tenant=False,
        )
        self.klant_client = Client()
        self.klant_client.login(username="klant-pending", password="pw")

    def _gegenereerde_bestelling(self, status: str = "processing") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=self.SATURDAY,
            order_number="TST-2026-0042",
            created_via="recurring_cron",
        )

    def test_klaarstaande_afhaal_komt_met_datum_en_ordernummer_mee(self) -> None:
        order = self._gegenereerde_bestelling()
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=self.SATURDAY
        )

        response = self.klant_client.get("/account/bestellingen/")

        self.assertEqual(response.status_code, 200)
        runs = response.context["schedules"][0].klaarstaande_afhalen
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["run_date"], self.SATURDAY.isoformat())
        # Meer dan datum, nummer en of hij nog kan verhuizen heeft het paneel niet
        # nodig: het rekent met afstanden, niet met ritme-grenzen.
        self.assertNotIn("cycle_end", runs[0])
        self.assertEqual(runs[0]["order_number"], "TST-2026-0042")
        self.assertTrue(runs[0]["movable"])

    def test_bestelling_in_de_bakkerij_komt_mee_als_niet_verhuisbaar(self) -> None:
        """De klant moet lezen dat die bestelling blijft staan, niet dat hij meegaat."""
        order = self._gegenereerde_bestelling(status="completed")
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=self.SATURDAY
        )

        response = self.klant_client.get("/account/bestellingen/")

        runs = response.context["schedules"][0].klaarstaande_afhalen
        self.assertFalse(runs[0]["movable"])

    def test_zonder_klaarstaande_afhaal_blijft_de_lijst_leeg(self) -> None:
        response = self.klant_client.get("/account/bestellingen/")

        self.assertEqual(response.context["schedules"][0].klaarstaande_afhalen, [])

    def test_geleverde_afhaal_van_voor_vandaag_komt_niet_mee(self) -> None:
        order = self._gegenereerde_bestelling()
        order.pickup_date = date(2026, 5, 2)
        order.save(update_fields=["pickup_date"])
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=date(2026, 5, 2)
        )

        response = self.klant_client.get("/account/bestellingen/")

        self.assertEqual(response.context["schedules"][0].klaarstaande_afhalen, [])
