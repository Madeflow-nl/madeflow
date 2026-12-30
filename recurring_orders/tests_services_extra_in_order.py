"""Service-tests: eenmalige extra direct in de klaarstaande bestelling (COMMIT_05).

FIXED_NOW = woensdag 6 mei 2026 12:00. Cutoff 18:00 + 2 dagen: de bestelling voor
vrijdag 8 mei is nog te wijzigen tot vandaag 18:00, die voor donderdag 7 mei ligt vast.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog, Tenant
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleExtraLine, ScheduleOrderLink
from recurring_orders.services import create_schedule
from recurring_orders.services.extra_in_order import (
    BestellingLigtVastError,
    haal_extra_weg_uit_bestelling,
    haal_weg_als_in_bestelling,
    probeer_in_klaarstaande_bestelling,
    voeg_extra_toe_aan_bestelling,
)
from recurring_orders.services.levering import eerstvolgende_levering
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InvalidProductForTemplateError,
)


class _ExtraInOrderBase(FrozenTimeMixin, TwoTenantTestCase):
    """Schedule (2x Brood) met een klaarstaande bestelling voor vrijdag 8 mei."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.client.force_login(self.user)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.brood = self._product(self.tenant, "Brood", Decimal("5.00"))
        self.croissant = self._product(self.tenant, "Croissant", Decimal("2.00"))
        template_order = self._order(date(2026, 4, 24))
        self._regel(template_order, self.brood, 2, Decimal("5.00"))
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 15),
            created_by_tenant=False,
        )
        self.schedule.refresh_from_db()
        self.klaar = self._klaarstaand(date(2026, 5, 8))

    def _product(self, tenant: Tenant, name: str, price: Decimal) -> Product:
        vat = self.vat_laag if tenant is self.tenant else self.other_vat_laag
        category = self.price_category if tenant is self.tenant else self.other_price_category
        product = Product.objects.create(tenant=tenant, name=name, vat_category=vat, is_active=True)
        ProductPrice.objects.create(product=product, category=category, price=price)
        return product

    def _order(self, pickup: date, **extra: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "fulfilment_type": "pickup",
            "pickup_date": pickup,
            "pickup_location": self.location,
        }
        velden.update(extra)
        return Order.objects.create(**velden)

    def _regel(
        self, order: Order, product: Product, qty: int, prijs: Decimal, **extra: Any
    ) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=prijs,
            total_price=prijs * qty,
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
            **extra,
        )

    def _klaarstaand(self, pickup: date, **extra: Any) -> Order:
        order = self._order(pickup, **extra)
        self._regel(order, self.brood, 2, Decimal("5.00"))
        order.recalculate_totals()
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=pickup)
        return order

    def _voeg_toe(self, product: Product, qty: int = 1) -> ScheduleExtraLine:
        return voeg_extra_toe_aan_bestelling(
            self.schedule,
            product,
            qty,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
            levering=eerstvolgende_levering(self.schedule),
        )


class VoegExtraToeTests(_ExtraInOrderBase):
    def test_nieuw_product_komt_als_regel_in_de_klaarstaande_bestelling(self) -> None:
        extra = self._voeg_toe(self.croissant, 3)
        regel = self.klaar.lines.get(product=self.croissant)
        self.assertEqual(regel.quantity, 3)
        self.assertEqual(extra.consumed_order, self.klaar)
        self.assertEqual(extra.consumed_order_line, regel)
        self.assertIsNotNone(extra.consumed_at)
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 2)

    def test_ordertotaal_gaat_omhoog(self) -> None:
        voor = Order.objects.get(pk=self.klaar.pk).total
        self._voeg_toe(self.croissant, 2)
        self.assertGreater(Order.objects.get(pk=self.klaar.pk).total, voor)

    def test_tweede_keer_zelfde_product_hoogt_op(self) -> None:
        self._voeg_toe(self.croissant, 2)
        extra = self._voeg_toe(self.croissant, 3)
        self.assertEqual(extra.quantity, 5)
        self.assertEqual(self.klaar.lines.get(product=self.croissant).quantity, 5)
        self.assertEqual(
            ScheduleExtraLine.objects.for_tenant(self.tenant)
            .filter(schedule=self.schedule)
            .count(),
            1,
        )

    def test_boven_twintig_opgeteld_weigert(self) -> None:
        from recurring_orders.services.extra_lines import InvalidExtraQuantityError

        self._voeg_toe(self.croissant, 15)
        with self.assertRaises(InvalidExtraQuantityError):
            self._voeg_toe(self.croissant, 6)
        self.assertEqual(self.klaar.lines.get(product=self.croissant).quantity, 15)

    def test_vaste_regel_met_optie_blijft_onaangeroerd(self) -> None:
        met_optie = self._regel(
            self.klaar,
            self.croissant,
            1,
            Decimal("2.50"),
            selected_options=[{"name": "Gesneden", "price": "0.50"}],
        )
        self._voeg_toe(self.croissant, 1)
        met_optie.refresh_from_db()
        self.assertEqual(met_optie.quantity, 1)
        self.assertEqual(met_optie.unit_price, Decimal("2.50"))
        self.assertEqual(self.klaar.lines.filter(product=self.croissant).count(), 2)

    def test_logt_activiteit(self) -> None:
        self._voeg_toe(self.croissant, 1)
        acties = ActivityLog.objects.for_tenant(self.tenant).filter(
            action="recurring_extra_added_to_order", target_id=self.schedule.pk
        )
        self.assertEqual(acties.count(), 1)


class WeigerTests(_ExtraInOrderBase):
    def test_na_de_cutoff_weigert_zonder_sporen(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        # Klik een minuut na de cutoff, met de levering die de kaart vóór 18:00 las.
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with (
            patch("django.utils.timezone.now", return_value=na_cutoff),
            self.assertRaises(BestellingLigtVastError),
        ):
            voeg_extra_toe_aan_bestelling(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
                levering=levering,
            )
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_bestelling_die_al_vastligt_weigert(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        with self.assertRaises(BestellingLigtVastError):
            self._voeg_toe(self.croissant, 1)

    def test_afgeronde_bestelling_weigert(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        Order.objects.filter(pk=self.klaar.pk).update(status="completed")
        with self.assertRaises(BestellingLigtVastError):
            voeg_extra_toe_aan_bestelling(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
                levering=levering,
            )

    def test_online_betaalde_bestelling_weigert(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(payment_method="mollie")
        with self.assertRaises(BestellingLigtVastError):
            self._voeg_toe(self.croissant, 1)

    def test_bestelling_van_een_ander_schedule_weigert(self) -> None:
        levering = eerstvolgende_levering(self.schedule)
        ScheduleOrderLink.objects.filter(order=self.klaar).delete()
        with self.assertRaises(BestellingLigtVastError):
            voeg_extra_toe_aan_bestelling(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
                levering=levering,
            )

    def test_product_van_een_andere_tenant_weigert(self) -> None:
        vreemd = self._product(self.other_tenant, "Vreemd", Decimal("1.00"))
        with self.assertRaises(InvalidProductForTemplateError):
            self._voeg_toe(vreemd, 1)
        self.assertFalse(self.klaar.lines.filter(product=vreemd).exists())

    def test_capaciteit_vol_weigert_zonder_sporen(self) -> None:
        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityExceededError):
            self._voeg_toe(self.croissant, 3)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_geen_klaarstaande_bestelling_weigert(self) -> None:
        self.klaar.delete()
        with self.assertRaises(BestellingLigtVastError):
            self._voeg_toe(self.croissant, 1)

    def test_cadeauorder_weigert(self) -> None:
        from orders.services.order_edit import OrderEditNotAllowed

        with (
            patch(
                "recurring_orders.services.extra_in_order.ensure_customer_lines_allowed",
                side_effect=OrderEditNotAllowed("GIFT_ORDER_LOCKED"),
            ),
            self.assertRaises(InvalidProductForTemplateError),
        ):
            self._voeg_toe(self.croissant, 1)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())

    def test_leeftijd_van_de_test_klok(self) -> None:
        # Borging dat de klok in deze klasse vast staat (FrozenTimeMixin).
        self.assertEqual(timezone.localdate(), date(2026, 5, 6))
        assert self.klaar.pickup_date is not None
        self.assertEqual(self.klaar.pickup_date - timezone.localdate(), timedelta(days=2))


class HaalExtraWegTests(_ExtraInOrderBase):
    def test_haalt_de_eigen_regel_weg(self) -> None:
        extra = self._voeg_toe(self.croissant, 2)
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 2)

    def test_samengevoegde_regel_gaat_alleen_omlaag(self) -> None:
        # 2x Brood staat vast; 1x Brood extra voegt samen tot 3x. Weghalen: terug naar 2x.
        extra = self._voeg_toe(self.brood, 1)
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 3)
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        regel = self.klaar.lines.get(product=self.brood)
        self.assertEqual(regel.quantity, 2)
        self.assertEqual(regel.total_price, regel.unit_price * 2)

    def test_ordertotaal_terug_naar_af(self) -> None:
        voor = Order.objects.get(pk=self.klaar.pk).total
        extra = self._voeg_toe(self.croissant, 2)
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.assertEqual(Order.objects.get(pk=self.klaar.pk).total, voor)

    def test_na_de_cutoff_weigert_en_laat_alles_staan(self) -> None:
        extra = self._voeg_toe(self.croissant, 1)
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with (
            patch("django.utils.timezone.now", return_value=na_cutoff),
            self.assertRaises(BestellingLigtVastError),
        ):
            haal_extra_weg_uit_bestelling(
                extra, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
        self.assertTrue(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )

    def test_regel_al_door_de_balie_weggehaald(self) -> None:
        # De extra is dan al losgemaakt (extra_regel_bewaking); een oude kaart krijgt
        # een eerlijke melding en de vaste regel blijft staan.
        from recurring_orders.services.extra_lines import ExtraLineConsumedError, remove_extra_line

        extra = self._voeg_toe(self.croissant, 1)
        self.klaar.lines.filter(product=self.croissant).delete()
        extra.refresh_from_db()
        with self.assertRaisesMessage(ExtraLineConsumedError, "is al uit je bestelling gehaald"):
            remove_extra_line(extra, actor_user=self.user)
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 2)

    def test_logt_activiteit(self) -> None:
        extra = self._voeg_toe(self.croissant, 1)
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="recurring_extra_removed_from_order", target_id=self.schedule.pk)
            .exists()
        )


class RouteringTests(_ExtraInOrderBase):
    def test_add_extra_line_kiest_de_klaarstaande_bestelling(self) -> None:
        from recurring_orders.services.extra_lines import add_extra_line

        extra = add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        self.assertEqual(extra.consumed_order, self.klaar)

    def test_add_extra_line_na_cutoff_gaat_naar_de_volgende_run(self) -> None:
        from recurring_orders.services.extra_lines import add_extra_line

        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        with patch("recurring_orders.services.extra_lines.enqueue"):
            extra = add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        self.assertIsNone(extra.consumed_order)

    def test_remove_extra_line_haalt_uit_de_bestelling(self) -> None:
        from recurring_orders.services.extra_lines import add_extra_line, remove_extra_line

        extra = add_extra_line(self.schedule, self.croissant, 1, actor_user=self.user)
        remove_extra_line(extra, actor_user=self.user)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())


class HelperTests(_ExtraInOrderBase):
    def test_probeer_geeft_de_extra_bij_een_klaarstaande_bestelling(self) -> None:
        extra = probeer_in_klaarstaande_bestelling(
            self.schedule, self.croissant, 1, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )
        assert extra is not None
        self.assertEqual(extra.consumed_order, self.klaar)

    def test_probeer_geeft_none_als_de_bestelling_vastligt(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        self.assertIsNone(
            probeer_in_klaarstaande_bestelling(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
            )
        )

    def test_haal_weg_als_in_bestelling_false_voor_een_open_extra(self) -> None:
        open_extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertFalse(
            haal_weg_als_in_bestelling(
                open_extra, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
        )

    def test_haal_weg_als_in_bestelling_na_cutoff_geeft_consumed_error(self) -> None:
        from recurring_orders.services.extra_lines import ExtraLineConsumedError

        extra = self._voeg_toe(self.croissant, 1)
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with (
            patch("django.utils.timezone.now", return_value=na_cutoff),
            self.assertRaises(ExtraLineConsumedError),
        ):
            haal_weg_als_in_bestelling(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)


class AanpassingsMailTests(_ExtraInOrderBase):
    _ENQUEUE = "notifications.email_queue.enqueue.enqueue"

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

    def test_erbij_zet_een_mail_klaar(self) -> None:
        with patch(self._ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self._voeg_toe(self.croissant, 2)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "recurring_order_adjusted")
        self.assertEqual(kwargs["context_ids"]["richting"], "erbij")
        self.assertEqual(kwargs["context_ids"]["quantity"], 2)
        self.assertEqual(kwargs["context_ids"]["order_id"], self.klaar.pk)

    def test_eraf_zet_een_mail_klaar(self) -> None:
        with patch(self._ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._voeg_toe(self.croissant, 1)
        with patch(self._ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            haal_extra_weg_uit_bestelling(
                extra, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
        self.assertEqual(enqueue.call_args.kwargs["context_ids"]["richting"], "eraf")

    def test_zonder_email_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with patch(self._ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self._voeg_toe(self.croissant, 1)
        enqueue.assert_not_called()

    def _render(self, richting: str, product: Product, quantity: int) -> tuple[str, str]:
        from notifications.email_queue._renderers_recurring import render_recurring_order_adjusted

        subject, html, _plain, _from = render_recurring_order_adjusted(
            self.tenant.id,
            {
                "order_id": self.klaar.pk,
                "schedule_id": self.schedule.pk,
                "product_id": product.pk,
                "quantity": quantity,
                "richting": richting,
            },
        )
        return subject, html

    def test_mail_noemt_dag_wijziging_en_eenmalige_regel(self) -> None:
        with patch(self._ENQUEUE):
            self._voeg_toe(self.croissant, 1)
        subject, html = self._render("erbij", self.croissant, 1)
        self.assertEqual(subject, "Je bestelling van vrijdag 08 mei is eenmalig aangepast")
        self.assertIn("1x Croissant erbij", html)
        self.assertIn("Croissant (eenmalig)", html)
        self.assertIn(">Je bestelling</td>", html)
        self.assertNotIn(">Je vaste bestelling</td>", html)
        self.assertIn("Iets erbij of eraf kan tot woensdag 06 mei, 18:00, via je account.", html)

    def test_samengevoegde_regel_noemt_hoeveel_eenmalig(self) -> None:
        with patch(self._ENQUEUE):
            self._voeg_toe(self.brood, 1)
        _subject, html = self._render("erbij", self.brood, 1)
        self.assertIn("Brood (waarvan 1 eenmalig)", html)

    def test_eraf_zin(self) -> None:
        _subject, html = self._render("eraf", self.croissant, 1)
        self.assertIn("1x Croissant eraf", html)
        self.assertIn("minder", html)

    def test_onbekende_richting_is_permanent(self) -> None:
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            self._render("ergens", self.croissant, 1)

    def test_order_van_een_andere_tenant_is_permanent(self) -> None:
        from notifications.email_queue._renderers_recurring import render_recurring_order_adjusted
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            render_recurring_order_adjusted(
                self.other_tenant.id,
                {
                    "order_id": self.klaar.pk,
                    "schedule_id": self.schedule.pk,
                    "product_id": self.croissant.pk,
                    "quantity": 1,
                    "richting": "erbij",
                },
            )

    def test_kaartcomponent_houdt_standaardkop_voor_de_andere_mails(self) -> None:
        from django.template.loader import render_to_string

        html = render_to_string(
            "emails/components/_recurring_card.html", {"kaart_regels": [], "kaart_totaal": "0,00"}
        )
        self.assertIn(">Je vaste bestelling</td>", html)


class GeneratorExtraTests(_ExtraInOrderBase):
    """Koude blik bevinding 5: de generator zette al 2 croissants eenmalig in de bestelling."""

    def setUp(self) -> None:
        super().setUp()
        self._regel(self.klaar, self.croissant, 1, Decimal("2.00"))
        gen_regel = self._regel(self.klaar, self.croissant, 2, Decimal("2.00"))
        self.gen_extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=2,
            created_by_actor=ActorType.CUSTOMER,
            consumed_at=timezone.now(),
            consumed_order=self.klaar,
        )
        self.assertIsNotNone(gen_regel)

    def _croissants(self) -> int:
        return sum(r.quantity for r in self.klaar.lines.filter(product=self.croissant))

    def test_kaart_extra_is_een_eigen_extra(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            extra = self._voeg_toe(self.croissant, 1)
        self.assertNotEqual(extra.pk, self.gen_extra.pk)
        self.assertEqual(extra.quantity, 1)
        self.gen_extra.refresh_from_db()
        self.assertEqual(self.gen_extra.quantity, 2)
        self.assertEqual(self._croissants(), 4)

    def test_kruisje_haalt_alleen_de_kaart_extra_weg(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            extra = self._voeg_toe(self.croissant, 1)
            haal_extra_weg_uit_bestelling(
                extra, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
        self.assertEqual(self._croissants(), 3)
        self.assertTrue(ScheduleExtraLine.objects.filter(pk=self.gen_extra.pk).exists())


class AanpassingsMailBtwTests(_ExtraInOrderBase):
    """Koude blik bevinding 7: regels en totaal in dezelfde btw-weergave als de klant."""

    def _som_en_totaal(self) -> tuple[Decimal, Decimal]:
        from notifications.context.recurring_order_adjusted import (
            build_recurring_order_adjusted_context,
        )

        with patch("notifications.email_queue.enqueue.enqueue"):
            self._voeg_toe(self.croissant, 1)
        order = Order.objects.get(pk=self.klaar.pk)
        ctx = build_recurring_order_adjusted_context(
            order, self.schedule, self.croissant, 1, "erbij"
        )

        def bedrag(tekst: str) -> Decimal:
            return Decimal(tekst.replace(",", "."))

        return sum((bedrag(r["bedrag"]) for r in ctx["kaart_regels"]), Decimal("0")), bedrag(
            ctx["kaart_totaal"]
        )

    def test_zakelijke_klant_excl_btw_telt_op(self) -> None:
        self.price_category.display_incl_vat = False
        self.price_category.save(update_fields=["display_incl_vat"])
        som, totaal = self._som_en_totaal()
        self.assertEqual(som, totaal)

    def test_particulier_incl_btw_telt_op(self) -> None:
        self.price_category.display_incl_vat = True
        self.price_category.save(update_fields=["display_incl_vat"])
        som, totaal = self._som_en_totaal()
        self.assertEqual(som, totaal)


class PrijswijzigingTests(_ExtraInOrderBase):
    """Koude blik ronde 2, bevinding 5: tussen twee keer erbij verandert de prijs."""

    def test_kruisjes_halen_samen_alles_weg(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            eerste = self._voeg_toe(self.croissant, 1)
            ProductPrice.objects.filter(product=self.croissant).update(price=Decimal("3.00"))
            tweede = self._voeg_toe(self.croissant, 1)
            self.assertNotEqual(eerste.consumed_order_line_id, tweede.consumed_order_line_id)
            self.assertNotEqual(eerste.pk, tweede.pk)
            haal_extra_weg_uit_bestelling(
                tweede, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
            eerste.refresh_from_db()
            haal_extra_weg_uit_bestelling(
                eerste, actor_user=self.user, actor_type=ActorType.CUSTOMER
            )
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
