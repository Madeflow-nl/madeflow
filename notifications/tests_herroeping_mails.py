"""Mail ontvangstbevestiging herroeping + bewijs-haak (herroepingsknop COMMIT_05)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import fakeredis
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.email_queue import tasks
from notifications.email_queue._renderers_herroeping import (
    bewaar_bakker_gemeld,
    bewaar_bevestiging_verstuurd,
    herroeping_regels,
    render_herroeping_bakker,
    render_herroeping_ontvangen,
)
from notifications.email_queue.tasks import (
    MAIL_TYPE_REGISTRY,
    NA_VERZENDEN_REGISTRY,
    send_email_task,
)
from notifications.exceptions import MailgunPermanent
from orders.models import Herroeping, HerroepingRegel, Order, OrderLine, Retour
from orders.services.herroeping import ontvangen_tekst, plan_herroeping_mails
from products.models import Product


class HerroepingMailBasis(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 8, 14, 32, 0)

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("16"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            payment_method="pin",
            order_number="T-7",
        )
        self.order.set_tracking_token()
        self.order.save()
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("8"),
            total_price=Decimal("16"),
        )
        self.h = Herroeping.objects.create(
            tenant=self.tenant,
            order=self.order,
            naam="Klant",
            email="klant@example.com",
            ontvangen_op=timezone.now(),
            voor_verzending=True,
            hele_bestelling=True,
        )
        HerroepingRegel.objects.create(herroeping=self.h, orderregel=regel, aantal=2)

    def _ids(self) -> dict[str, int]:
        return {"order_id": self.order.pk, "herroeping_id": self.h.pk}

    def _render(self) -> tuple[str, str]:
        subject, html, plain, _from = render_herroeping_ontvangen(self.tenant.pk, self._ids())
        self.assertNotIn("{{", html)
        self.assertNotIn("{%", plain)
        return subject, html


class RenderTests(HerroepingMailBasis):
    def test_geregistreerd_met_haak(self) -> None:
        self.assertIn("herroeping_ontvangen", MAIL_TYPE_REGISTRY)
        self.assertIn("herroeping_ontvangen", NA_VERZENDEN_REGISTRY)

    def test_voor_verzending_hele_bestelling(self) -> None:
        subject, html = self._render()
        self.assertEqual(subject, "We hebben je herroeping ontvangen (T-7)")
        self.assertIn("donderdag 8 oktober 2026 om 14:32", html)
        self.assertIn(ontvangen_tekst(self.h), html)
        self.assertIn("Dit herroep je", html)
        self.assertIn(">Koffie</td>", html)
        self.assertIn(">2x</td>", html)
        self.assertEqual(herroeping_regels(self.h), ["2x Koffie"])
        self.assertIn("We sturen niets en betalen je terug", html)
        self.assertNotIn("Betaal je retourlabel", html)

    def test_na_verzending_met_retour(self) -> None:
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(self.tenant, "retourlabel")
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False, retour=retour)
        _s, html = self._render()
        self.assertIn("€ 8,95", html)
        self.assertNotIn("retourcode", html)  # na een herroeping kan geen code meer (koude blik 4)
        self.assertIn("Label betalen", html)
        self.assertIn("Betaal je retourlabel", html)
        self.assertIn(f"/bestelling/{self.order.tracking_token}/", html)

    def test_na_verzending_zonder_koppeling(self) -> None:
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False)
        _s, html = self._render()
        self.assertIn("We nemen contact met je op over het terugsturen", html)
        self.assertNotIn("Betaal je retourlabel", html)

    def test_andere_tenant_of_weg_geen_mail(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_herroeping_ontvangen(self.other_tenant.pk, self._ids())
        with self.assertRaises(MailgunPermanent):
            render_herroeping_ontvangen(self.tenant.pk, {"herroeping_id": 999999})


@override_settings(BAKERY_NOTIFICATION_EMAIL="")
class InplannenTests(HerroepingMailBasis):
    def test_enqueue_met_ids_en_sleutel(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        enqueue.assert_called_once_with(
            tenant_id=self.tenant.pk,
            mail_type="herroeping_ontvangen",
            recipient="klant@example.com",
            context_ids=self._ids(),
            idempotency_key=f"herroeping-ontvangen-{self.h.pk}",
        )

    def test_geen_adres_geen_mail_record_blijft(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        enqueue.assert_not_called()
        self.assertTrue(Herroeping.objects.for_tenant(self.tenant).filter(pk=self.h.pk).exists())

    def test_broker_weg_geeft_geen_fout_mail_in_dead_letter(self) -> None:
        from notifications.models import FailedOutboundEmail

        with (
            patch(
                "notifications.email_queue.enqueue.send_email_task.delay",
                side_effect=ConnectionError("broker niet bereikbaar"),
            ),
            self.assertLogs("orders.services.herroeping", level="ERROR"),
        ):
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        self.assertTrue(
            FailedOutboundEmail.objects.filter(mail_type="herroeping_ontvangen").exists()
        )

    def test_andere_tenant_plant_niets(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            plan_herroeping_mails(self.other_tenant.pk, self.h.pk)
        enqueue.assert_not_called()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BewijsHaakTests(HerroepingMailBasis):
    def _verstuur(self) -> None:
        kwargs: dict[str, Any] = {
            "tenant_id": self.tenant.pk,
            "mail_type": "herroeping_ontvangen",
            "recipient": "klant@example.com",
            "context_ids": self._ids(),
            "idempotency_key": f"herroeping-ontvangen-{self.h.pk}",
        }
        with (
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis()),
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)),
        ):
            send_email_task.apply(kwargs=kwargs, throw=True)

    def test_na_verzenden_staat_bewijs_op_record(self) -> None:
        self._verstuur()
        self.assertEqual(len(mail.outbox), 1)
        self.h.refresh_from_db()
        self.assertEqual(self.h.bevestiging_verstuurd_op, timezone.now())

    def test_haak_is_idempotent(self) -> None:
        bewaar_bevestiging_verstuurd(self.tenant.pk, self._ids(), "id-1")
        bewaar_bevestiging_verstuurd(self.tenant.pk, self._ids(), "id-2")
        self.h.refresh_from_db()
        self.assertEqual(self.h.bevestiging_message_id, "id-1")

    def test_haak_van_andere_tenant_raakt_niets(self) -> None:
        bewaar_bevestiging_verstuurd(self.other_tenant.pk, self._ids(), "id-1")
        self.h.refresh_from_db()
        self.assertIsNone(self.h.bevestiging_verstuurd_op)

    def test_fout_in_haak_laat_verzending_niet_falen(self) -> None:
        def _boom(tenant_id: int, context_ids: dict[str, Any], message_id: str) -> None:
            raise RuntimeError("haak stuk")

        with patch.dict(tasks.NA_VERZENDEN_REGISTRY, {"herroeping_ontvangen": _boom}):
            with self.assertLogs("notifications.email_queue.tasks", level="ERROR"):
                self._verstuur()
        self.assertEqual(len(mail.outbox), 1)


@override_settings(BAKERY_NOTIFICATION_EMAIL="")
class BakkerMailTests(HerroepingMailBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.notification_preference = "both"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

    def _bakker_calls(self, enqueue: Any) -> list[Any]:
        return [c for c in enqueue.call_args_list if c.kwargs["mail_type"] == "herroeping_bakker"]

    def test_ingepland_naar_bakker(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        (call,) = self._bakker_calls(enqueue)
        self.assertEqual(call.kwargs["recipient"], "bakker@example.com")
        self.assertEqual(call.kwargs["idempotency_key"], f"herroeping-bakker-{self.h.pk}")
        self.assertEqual(call.kwargs["context_ids"], self._ids())

    def test_fallback_adres(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        with (
            override_settings(BAKERY_NOTIFICATION_EMAIL="vangnet@example.com"),
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
        ):
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        self.assertEqual(self._bakker_calls(enqueue)[0].kwargs["recipient"], "vangnet@example.com")

    def test_voorkeur_inbox_geeft_bel_melding(self) -> None:
        from alerts.models import Alert

        self.tenant.notification_preference = "inbox"
        self.tenant.save()
        with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
            plan_herroeping_mails(self.tenant.pk, self.h.pk)
        self.assertEqual(self._bakker_calls(enqueue), [])
        alert = Alert.objects.get(tenant=self.tenant, alert_type="herroeping")
        self.assertIn("T-7 niet versturen", alert.title)
        self.assertIn(f"/orders/{self.order.pk}/", alert.link)

    def test_geen_adres_of_voorkeur_uit_geen_mail(self) -> None:
        for velden in ({"notification_email": ""}, {"notification_preference": "inbox"}):
            for veld, waarde in velden.items():
                setattr(self.tenant, veld, waarde)
            self.tenant.save()
            with patch("notifications.email_queue.enqueue.enqueue") as enqueue:
                plan_herroeping_mails(self.tenant.pk, self.h.pk)
            self.assertEqual(self._bakker_calls(enqueue), [], velden)
            self.tenant.notification_email = "bakker@example.com"
            self.tenant.notification_preference = "both"
            self.tenant.save()

    def test_render_voor_verzending(self) -> None:
        subject, html, plain, _from = render_herroeping_bakker(self.tenant.pk, self._ids())
        self.assertEqual(subject, "Herroeping vóór verzending: T-7 niet versturen")
        self.assertIn("donderdag 8 oktober 2026 om 14:32", html)
        self.assertIn("2x Koffie", html)
        self.assertIn("Verstuur deze bestelling niet", html)
        self.assertIn(f"/orders/{self.order.pk}/", html)
        self.assertNotIn("{{", html)
        self.assertIn("Open de bestelling:", plain)

    def test_render_na_verzending(self) -> None:
        Herroeping.objects.filter(pk=self.h.pk).update(voor_verzending=False)
        subject, html, _p, _f = render_herroeping_bakker(self.tenant.pk, self._ids())
        self.assertEqual(subject, "Herroeping ontvangen: T-7")
        self.assertIn("Neem contact op met de klant", html)

    def test_andere_tenant_geen_mail(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_herroeping_bakker(self.other_tenant.pk, self._ids())

    def test_bakker_gemeld_na_verzenden(self) -> None:
        bewaar_bakker_gemeld(self.tenant.pk, self._ids(), "m-1")
        self.h.refresh_from_db()
        self.assertEqual(self.h.bakker_gemeld_op, timezone.now())
        self.assertIn("herroeping_bakker", NA_VERZENDEN_REGISTRY)


class OnbetaaldTests(HerroepingMailBasis):
    def test_onbetaald_belooft_geen_terugbetaling(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(payment_method="not_paid")
        _s, html, _p, _f = render_herroeping_ontvangen(self.tenant.pk, self._ids())
        self.assertIn("je hoeft daar niets voor te betalen", html)
        self.assertNotIn("betalen je terug", html)
        _s, html, _p, _f = render_herroeping_bakker(self.tenant.pk, self._ids())
        self.assertIn("Er is nog niets betaald", html)
