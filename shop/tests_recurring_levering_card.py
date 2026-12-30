"""Kaart in Mijn herhalingen: states A/B/C en "Volgende" uit de eerstvolgende levering.

FIXED_NOW = woensdag 6 mei 2026 12:00. Cutoff 18:00 + 2 dagen: een bestelling voor
vrijdag 8 mei is nog te wijzigen, een voor donderdag 7 mei ligt vast.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services import create_schedule
from recurring_orders.services.extra_lines import add_extra_line
from shop.views.recurring_levering import annoteer_levering

PAGINA = "/account/bestellingen/"


@override_settings(ROOT_URLCONF="shop.urls")
class _LeveringKaartBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.klant_user = User.objects.create_user(username="klantlevering", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.klant_client = Client()
        self.klant_client.login(username="klantlevering", password="pw")
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.brood = self._product("Brood", Decimal("5.00"))
        self.croissant = self._product("Croissant", Decimal("2.00"))
        self.schedule = self._schedule()

    def _product(self, naam: str, prijs: Decimal) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(product=product, category=self.price_category, price=prijs)
        return product

    def _order(self, pickup: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _schedule(self) -> OrderSchedule:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self._order(date(2026, 4, 24)),
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 15),
            created_by_tenant=False,
        )
        schedule.refresh_from_db()
        return schedule

    def _klaar(self, pickup: date, schedule: OrderSchedule | None = None) -> Order:
        order = self._order(pickup)
        ScheduleOrderLink.objects.create(
            schedule=schedule or self.schedule, order=order, run_date=pickup
        )
        return order

    def _kaart(self) -> Any:
        response = self.klant_client.get(PAGINA)
        self.assertEqual(response.status_code, 200)
        return next(s for s in response.context["schedules"] if s.pk == self.schedule.pk)


@override_settings(ROOT_URLCONF="shop.urls")
class LeveringKaartTests(_LeveringKaartBase):
    """States A/B/C in de kaart-context."""

    def test_a_niets_klaar(self) -> None:
        kaart = self._kaart()
        self.assertEqual(kaart.kaart_state, "A")
        self.assertEqual(kaart.volgende_datum, date(2026, 5, 15))
        self.assertEqual(kaart.nieuwe_extra_datum, date(2026, 5, 15))
        self.assertEqual(kaart.extras_in_bestelling, [])

    def test_b_klaar_en_te_wijzigen(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        with patch("notifications.email_queue.enqueue.enqueue"):
            add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.klant_user,
                actor_type=ActorType.CUSTOMER,
            )
        kaart = self._kaart()
        self.assertEqual(kaart.kaart_state, "B")
        self.assertEqual(kaart.volgende_datum, date(2026, 5, 8))
        self.assertEqual(kaart.levering_order_number, order.order_number or "")
        self.assertEqual(kaart.nieuwe_extra_datum, date(2026, 5, 8))
        self.assertEqual(kaart.wijzigen_tot.hour, 18)
        self.assertEqual(kaart.wijzigen_tot.date(), date(2026, 5, 6))
        self.assertEqual([e.product_id for e in kaart.extras_in_bestelling], [self.croissant.pk])
        self.assertIsNotNone(kaart.extras_in_bestelling[0].regel_totaal)

    def test_c_klaar_maar_vast(self) -> None:
        self._klaar(date(2026, 5, 7))
        kaart = self._kaart()
        self.assertEqual(kaart.kaart_state, "C")
        self.assertEqual(kaart.volgende_datum, date(2026, 5, 7))
        self.assertEqual(kaart.nieuwe_extra_datum, date(2026, 5, 15))
        self.assertEqual(kaart.extras_in_bestelling, [])

    def test_annoteren_kost_een_vast_aantal_queries(self) -> None:
        self._klaar(date(2026, 5, 8))
        # 3 = links + prijs + overgeslagen dagen (COMMIT_18, één query voor alle kaarten);
        # het blijft gelijk bij meer kaarten, dat is wat deze test bewaakt.
        een = [OrderSchedule.objects.for_tenant(self.tenant).get(pk=self.schedule.pk)]
        with self.assertNumQueries(3):
            annoteer_levering(een, self.tenant)
        for _ in range(3):
            extra = self._schedule()
            self._klaar(date(2026, 5, 8), schedule=extra)
        alle = list(OrderSchedule.objects.for_tenant(self.tenant).order_by("pk"))
        with self.assertNumQueries(3):
            annoteer_levering(alle, self.tenant)


@override_settings(ROOT_URLCONF="shop.urls")
class LeveringKaartRenderTests(_LeveringKaartBase):
    """Wat de klant leest: teksten uit het UI-anker, datums voluit."""

    def _html(self) -> str:
        # Witruimte samenvouwen zoals de browser doet: djLint mag zinnen afbreken.
        return " ".join(self.klant_client.get(PAGINA).content.decode().split())

    def test_b_teksten(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        with patch("notifications.email_queue.enqueue.enqueue"):
            add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.klant_user,
                actor_type=ActorType.CUSTOMER,
            )
        html = self._html()
        self.assertIn("Volgende: <strong>vrijdag 08 mei 2026</strong>", html)
        self.assertIn(
            f"Je bestelling van vrijdag 08 mei staat klaar ({order.order_number}). "
            "Iets erbij of eraf kan tot woensdag 06 mei, 18:00.",
            html,
        )
        self.assertIn("In je bestelling van vrijdag 08 mei (eenmalig)", html)
        self.assertIn('aria-label="Haal Croissant uit je bestelling van vrijdag 08 mei"', html)
        self.assertIn("Vrijdag 08 mei: € ", html)
        self.assertIn("Eenmalig erbij voor vrijdag 08 mei", html)

    def test_c_teksten(self) -> None:
        self._klaar(date(2026, 5, 7))
        html = self._html()
        self.assertIn("Volgende: <strong>donderdag 07 mei 2026</strong>", html)
        self.assertIn("<strong>Je bestelling voor donderdag 07 mei ligt vast.</strong>", html)
        self.assertIn("Wijzigen kon tot dinsdag 05 mei, 18:00.", html)
        self.assertIn("komt in je bestelling van <strong>vrijdag 15 mei</strong>", html)
        self.assertIn("Eenmalig erbij voor vrijdag 15 mei", html)
        self.assertNotIn("staat klaar. Iets erbij", html)

    def test_a_teksten(self) -> None:
        html = self._html()
        self.assertIn("Volgende: <strong>vrijdag 15 mei 2026</strong>", html)
        self.assertNotIn("ligt vast", html)
        self.assertIn("Eenmalig erbij voor vrijdag 15 mei", html)


@override_settings(ROOT_URLCONF="shop.urls")
class SlaOverBevestigingPaginaTests(FrozenTimeMixin, MadeFlowTestCase):
    """De pagina levert de bevestiging; Sla over doet niets zonder die tussenstap."""

    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="klantbevestiging", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.create(
            user=klant, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        # Sinds COMMIT_21 staat het blok (met de modals) er alleen bij een vaste bestelling.
        startorder = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("1.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 4, 1),
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=startorder,
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=False,
        )
        self.client_klant = Client()
        self.client_klant.login(username="klantbevestiging", password="pw")

    def test_sla_over_opent_de_bevestiging(self) -> None:
        html = self.client_klant.get(PAGINA).content.decode()
        self.assertIn('@rec-skip="openSkip($event.detail)"', html)
        self.assertNotIn("skipNextRun(", html)
        self.assertIn('aria-labelledby="rec-skip-titel"', html)
        self.assertIn("css/shop-order-card.css", html)
        self.assertIn("js/webshop/recurring_confirm.js", html)

    def test_pauzeer_en_stoppen_tonen_de_bevestiging(self) -> None:
        html = self.client_klant.get(PAGINA).content.decode()
        self.assertIn('@rec-stop="openStop($event.detail)"', html)
        self.assertIn('aria-labelledby="rec-stop-titel"', html)
        self.assertIn('x-text="pauzeKnop()"', html)
        self.assertIn("Stop mijn vaste bestelling", html)


@override_settings(ROOT_URLCONF="shop.urls")
class IntrekkenTests(_LeveringKaartBase):
    def test_wachtende_afspraak_trekt_in_zonder_stop_bevestiging(self) -> None:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        html = self.klant_client.get(PAGINA).content.decode()
        self.assertIn(f"$dispatch('rec-intrekken', {self.schedule.id})", html)
        self.assertNotIn(f"$dispatch('rec-stop', {self.schedule.id})", html)


@override_settings(ROOT_URLCONF="shop.urls")
class WijzigMeldingTests(_LeveringKaartBase):
    def _html(self) -> str:
        return " ".join(self.klant_client.get(PAGINA).content.decode().split())

    def test_b_zegt_dat_het_ook_voor_de_klaarstaande_geldt(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        html = self._html()
        self.assertIn(
            f"Dit geldt ook voor je bestelling van <strong>vrijdag 08 mei</strong> ({order.order_number}), die al klaarstaat.",
            html,
        )
        self.assertIn("Aanpassen kan nog tot woensdag 06 mei, 18:00.", html)
        self.assertIn('x-show="linesDirty() || locationDirty()"', html)
        # De footer-hint zwijgt dan, zodat er niet twee datums staan (dateHint).
        self.assertIn("leveringMelding: true", html)
        # Het bestelnummer uit de melding gaat mee naar de server (409-grendel, koude blik 3).
        # escapejs maakt van "-" een \u002D (in JS dezelfde tekst).
        nummer = (order.order_number or "").replace("-", "\\u002D")
        self.assertIn(f"leveringOrder: '{nummer}'", html)

    def test_c_zegt_dat_het_vanaf_de_keer_erna_geldt(self) -> None:
        self._klaar(date(2026, 5, 7))
        html = self._html()
        self.assertIn(
            "Je bestelling van <strong>donderdag 07 mei</strong> ligt al vast en blijft zoals hij was. Dit geldt vanaf <strong>vrijdag 15 mei</strong>.",
            html,
        )

    def test_online_betaald_blijft_zoals_hij_was(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        Order.objects.filter(pk=order.pk).update(payment_method="mollie")
        html = self._html()
        self.assertIn("betaal je online en blijft daarom zoals hij was", html)

    def test_a_geen_melding(self) -> None:
        html = self._html()
        self.assertNotIn("Dit geldt ook voor je bestelling", html)
        self.assertNotIn("blijft zoals hij was", html)
        self.assertIn("leveringMelding: false", html)


@override_settings(ROOT_URLCONF="shop.urls")
class AfhaaldagKaartTests(_LeveringKaartBase):
    """Op de afhaaldag: deze week ligt vast, volgende week staat klaar (koude blik bevinding 1)."""

    def setUp(self) -> None:
        super().setUp()
        self._klaar(date(2026, 5, 7))
        self.volgende = self._klaar(date(2026, 5, 14))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(next_run_date=date(2026, 5, 21))

    def _html(self) -> str:
        return " ".join(self.klant_client.get(PAGINA).content.decode().split())

    def test_kaart_wijst_naar_volgende_week(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.klant_user,
                actor_type=ActorType.CUSTOMER,
            )
        html = self._html()
        self.assertIn("<strong>Je bestelling voor donderdag 07 mei ligt vast.</strong>", html)
        self.assertIn("komt in je bestelling van <strong>donderdag 14 mei</strong>", html)
        self.assertIn("In je bestelling van donderdag 14 mei (eenmalig)", html)
        self.assertIn("Eenmalig erbij voor donderdag 14 mei", html)
        self.assertIn("Dit geldt vanaf <strong>donderdag 14 mei</strong>.", html)


@override_settings(ROOT_URLCONF="shop.urls")
class LocatieKaartTests(_LeveringKaartBase):
    """Koude blik ronde 3, bevinding 3: "Volgende" en "Locatie" horen bij dezelfde bestelling."""

    def test_locatie_van_de_klaarstaande_bestelling(self) -> None:
        from orders.models import PickupLocation

        self._klaar(date(2026, 5, 7))  # ligt vast, op "Bakkerij"
        markt = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", address="Markt 1, 1234 AB Teststad"
        )
        template = self.schedule.template
        assert template is not None
        template.pickup_location = markt
        template.save(update_fields=["pickup_location"])
        html = " ".join(self.klant_client.get(PAGINA).content.decode().split())
        self.assertIn("Volgende: <strong>donderdag 07 mei 2026</strong>", html)
        self.assertIn("Locatie: Bakkerij", html)
        self.assertNotIn("Locatie: Markt", html)
