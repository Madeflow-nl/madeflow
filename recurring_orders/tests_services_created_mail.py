"""Bevestiging en activity-log bij het aanmaken van een vaste bestelling."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from unittest.mock import ANY, patch

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderLine, PickupLocation
from payments.models_mandate import MANDATE_STATUS_VALID, DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import create_schedule

RUN_DAY = date(2030, 6, 7)
_ENQUEUE = "recurring_orders.services.create.enqueue"


class ScheduleCreatedMailTests(MadeFlowTestCase):
    """Het rekeningpad bevestigt de afspraak precies eenmaal bij de juiste klant."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["name", "email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("8.00"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="pickup",
            pickup_date=date(2030, 5, 31),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.72"),
            tax_rate=Decimal("0.0900"),
        )

    def _create(
        self, *, via_mandate: bool = False, actor_user: object | None = None
    ) -> OrderSchedule:
        return create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
            via_mandate=via_mandate,
            actor_user=actor_user,
        )

    def test_een_mail_met_idempotency_key_op_afspraak(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            schedule = self._create()

        mock_enqueue.assert_called_once_with(
            tenant_id=self.tenant.id,
            mail_type="recurring_schedule_created",
            recipient="marieke@example.com",
            context_ids={"schedule_id": schedule.id},
            idempotency_key=f"recurring-schedule-created:{schedule.id}",
            # COMMIT_78C001: de vaste mailcontext in de taal van de vaste bestelling.
            communication_context=ANY,
        )

    def test_incassopad_krijgt_geen_tweede_mail(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            self._create(via_mandate=True)
        mock_enqueue.assert_not_called()

    def test_klant_zonder_email_geeft_geen_mail_en_geen_fout(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            self._create()
        mock_enqueue.assert_not_called()

    def test_aanmaken_door_bakker_staat_met_actor_in_activity_log(self) -> None:
        payload = {
            "customer": self.customer.id,
            "template_order": self.order.id,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": RUN_DAY.isoformat(),
        }
        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                "/api/order-schedules/",
                data=json.dumps(payload),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        entry = ActivityLog.objects.get(
            tenant=self.tenant,
            action="recurring_schedule_created",
            target_type="order_schedule",
            target_id=response.json()["id"],
        )
        self.assertEqual(entry.actor, self.user)

    def test_mail_noemt_inhoud_ritme_bedrag_stoppen_en_eerste_datum(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_schedule_created,
        )

        schedule = self._create()
        # Het factuurritme komt van het account (COMMIT_07); zonder account geen zin.
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        CustomerAccount.objects.create(
            user=User.objects.create_user(username="marieke@example.com"),
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="monthly",
        )
        from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY

        self.assertIs(
            MAIL_TYPE_REGISTRY["recurring_schedule_created"],
            render_recurring_schedule_created,
        )
        subject, html, plain, _from = render_recurring_schedule_created(
            self.tenant.id,
            {"schedule_id": schedule.id},
        )

        self.assertIn("vaste bestelling", subject.lower())
        for tekst in (
            "1x</strong> Lebrain",
            "Elke vrijdag",
            "vrijdag 7 juni 2030",
            "8,72",
            "Per week",
            "1x per maand een factuur",
            "Bekijk je vaste bestelling",
            "Aanpassen, toevoegen, pauzeren of stoppen kan altijd via je account.",
            "De Lindehoeve",
            "Ophalen op",
        ):
            self.assertIn(tekst, html)
        self.assertIn("vrijdag 7 juni 2030", plain)

    def test_renderer_weigert_afspraak_van_andere_tenant(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_schedule_created,
        )

        schedule = self._create()
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_created(
                self.tenant.id + 999,
                {"schedule_id": schedule.id},
            )

    def test_mail_zonder_haalbare_eerste_datum_rendert_geen_halve_zin(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_schedule_created,
        )

        schedule = self._create()
        with patch(
            "recurring_orders.services.mandate_overview.first_confirmable_run_date",
            return_value=None,
        ):
            _subject, html, plain, _from = render_recurring_schedule_created(
                self.tenant.id,
                {"schedule_id": schedule.id},
            )
        self.assertNotIn("voor het eerst op\n                <strong></strong>", html)
        self.assertNotIn("klaar op\n        <strong></strong>", html)
        self.assertIn("eerste afhaaldatum is nog niet bekend", plain)

    def test_mail_zonder_live_prijs_belooft_geen_nulbedrag(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_schedule_created,
        )

        schedule = self._create()
        ProductPrice.objects.filter(product=self.product).delete()
        _subject, html, _plain, _from = render_recurring_schedule_created(
            self.tenant.id,
            {"schedule_id": schedule.id},
        )
        self.assertIn("Prijs op aanvraag", html)
        self.assertNotIn("0,00 per keer", html)


class BezorgafspraakMailTests(MadeFlowTestCase):
    """De mails van een bezorgafspraak sturen niemand naar een afhaalpunt."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Restaurant De Lepel"
        self.customer.email = "keuken@example.com"
        self.customer.save(update_fields=["name", "email"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="delivery",
            delivery_date=date(2030, 5, 31),
            shipping_company="Restaurant De Lepel",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.72"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )

    def _html(self) -> str:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_schedule_created,
        )

        _subject, html, _plain, _from = render_recurring_schedule_created(
            self.tenant.id, {"schedule_id": self.schedule.id}
        )
        return html

    def test_mail_toont_het_bezorgblok_met_het_adres(self) -> None:
        html = self._html()

        self.assertIn("Bezorggegevens", html)
        self.assertIn("Keukenstraat 4", html)
        self.assertIn("1234 AB Teststad", html)

    def test_mail_stuurt_niemand_naar_een_afhaalpunt(self) -> None:
        html = self._html()

        self.assertNotIn("Afhaalgegevens", html)
        self.assertNotIn("Ophalen op", html)
        self.assertNotIn("voor je klaar bij", html)

    def test_de_zin_spreekt_over_bezorgen(self) -> None:
        html = self._html()

        self.assertIn("bezorgen we je bestelling", html)

    def test_zonder_adres_geen_verzonnen_regels(self) -> None:
        """Kan niet ontstaan via de poort; dit is het vangnet in de mail zelf."""
        template = self.schedule.template
        assert template is not None
        template.shipping_company = ""
        template.shipping_address_1 = ""
        template.shipping_postcode = ""
        template.shipping_city = ""
        template.save()

        html = self._html()

        self.assertIn("Bezorggegevens", html)
        self.assertNotIn("Keukenstraat 4", html)

    def _mandaat(self) -> DirectDebitMandate:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        return DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
            invite_sent_at=timezone.now(),
        )

    def test_bevestigingsverzoek_spreekt_over_bezorgen(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_request,
        )

        mandaat = self._mandaat()

        _s, html, _p, _f = render_recurring_mandate_request(
            self.tenant.id, {"mandate_id": mandaat.pk}
        )

        self.assertIn("Bezorggegevens", html)
        self.assertIn("Keukenstraat 4", html)
        self.assertNotIn("voor je klaar bij", html)

    def test_bevestigde_machtiging_spreekt_over_bezorgen(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_confirmed,
        )

        mandaat = self._mandaat()
        mandaat.status = MANDATE_STATUS_VALID
        mandaat.save(update_fields=["status"])

        _s, html, _p, _f = render_recurring_mandate_confirmed(
            self.tenant.id, {"mandate_id": mandaat.pk}
        )

        self.assertIn("bezorgen we je bestelling op", html)
        self.assertNotIn("ligt je bestelling voor je klaar bij", html)

    def test_eenmalige_extra_noemt_de_bezorging(self) -> None:
        from core.models.audit_log import ActorType
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added
        from recurring_orders.services.extra_lines import add_extra_line

        extra = add_extra_line(
            self.schedule, self.product, 1, actor_user=None, actor_type=ActorType.CUSTOMER
        )

        _s, html, _p, _f = render_recurring_extra_added(self.tenant.id, {"extra_id": extra.pk})

        self.assertIn("bezorgd op", html)
        self.assertNotIn("precies zoals hij was: Wekelijks bij", html)

    def test_verschuifmail_spreekt_over_bezorgen(self) -> None:
        from notifications.email_queue._renderers import render_recurring_closure_shifted

        _s, html, _p, _f = render_recurring_closure_shifted(
            self.tenant.id,
            {
                "schedule_id": self.schedule.id,
                "closed_date": "2030-05-31",
                "new_date": "2030-06-07",
            },
        )

        self.assertIn("bezorgd zou worden", html)
        self.assertNotIn("zou klaarstaan", html)
        self.assertNotIn("staat je bestelling gewoon klaar", html)

    def test_pauzemail_spreekt_over_bezorgen(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_paused

        _s, html, _p, _f = render_auto_recurring_paused(
            self.tenant.id,
            {"schedule_id": self.schedule.id, "resume_date": "2030-06-07"},
        )

        self.assertIn("Je volgende bezorging is weer op", html)
        self.assertNotIn("Je volgende afhaal", html)
