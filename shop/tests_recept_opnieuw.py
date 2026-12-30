"""Mijn bestellingen: "Mail opnieuw" bij een recept (COMMIT_10, docs/features/digitale-download.md)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from api.tests.test_webshop_order_digitaal import PDF
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, ReceptMail, ReceptMailSoort
from orders.services.digitaal import DAGGRENS_MELDING, DAGGRENS_PER_ADRES
from orders.services.recept_mail import OPNIEUW_NIET_BESCHIKBAAR, mail_recept_opnieuw
from products.models import Product

ENQUEUE = "notifications.email_queue.enqueue.enqueue"


@override_settings(ROOT_URLCONF="shop.urls")
class ReceptOpnieuwTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Anne de Bakker", email="anne@example.com"
        )
        gebruiker = User.objects.create_user("anne", "anne@example.com", "GoedWachtwoord123!")
        CustomerAccount.objects.create(user=gebruiker, customer=self.klant, tenant=self.tenant)
        self.web = Client()
        self.web.force_login(gebruiker)
        self.recept = Product.objects.create(
            name="Speltbrood, recept", tenant=self.tenant, is_active=True, is_digitaal=True
        )
        self.recept.download_bestand.save("r.pdf", ContentFile(PDF))
        self.regel = self._regel(self.klant)

    def _regel(self, klant: Customer) -> OrderLine:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status="completed",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0"),
            total_tax=Decimal("0"),
        )
        return OrderLine.objects.create(
            order=order,
            product=self.recept,
            quantity=1,
            unit_price=Decimal("0"),
            total_price=Decimal("0"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0.09"),
        )

    def _opnieuw(self, regel_id: int) -> tuple[bool, str]:
        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            return mail_recept_opnieuw(
                tenant=self.tenant, customer=self.klant, regel_id=regel_id, actor=None
            )

    def test_eigen_recept_opnieuw(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            gelukt, melding = mail_recept_opnieuw(
                tenant=self.tenant, customer=self.klant, regel_id=self.regel.pk, actor=None
            )
        self.assertTrue(gelukt)
        self.assertEqual(melding, "Speltbrood, recept is opnieuw gemaild naar anne@example.com.")
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "recept_download")
        self.assertTrue(
            ReceptMail.objects.for_tenant(self.tenant)
            .filter(soort=ReceptMailSoort.OPNIEUW)
            .exists()
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="recept_opnieuw_gemaild").exists()
        )

    def test_recept_van_een_andere_klant_niet(self) -> None:
        ander = Customer.objects.create(tenant=self.tenant, name="Bob", email="bob@example.com")
        self.assertEqual(self._opnieuw(self._regel(ander).pk), (False, OPNIEUW_NIET_BESCHIKBAAR))

    def test_inactief_recept_niet(self) -> None:
        Product.objects.filter(pk=self.recept.pk).update(is_active=False)
        self.assertEqual(self._opnieuw(self.regel.pk), (False, OPNIEUW_NIET_BESCHIKBAAR))

    def test_daggrens_telt_mee(self) -> None:
        for _ in range(DAGGRENS_PER_ADRES - 1):
            self.assertTrue(self._opnieuw(self.regel.pk)[0])
        # De bestelling zelf telt ook: 1 + 9 = 10, de volgende stuit op de grens.
        self.assertEqual(self._opnieuw(self.regel.pk), (False, DAGGRENS_MELDING))

    def test_post_stuurt_terug_met_melding(self) -> None:
        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            resp = self.web.post(f"/account/recept/{self.regel.pk}/opnieuw/", follow=True)
        self.assertEqual(resp.redirect_chain[-1][0], "/account/bestellingen/")
        self.assertIn("is opnieuw gemaild naar", resp.content.decode())

    def test_get_doet_niets(self) -> None:
        resp = self.web.get(f"/account/recept/{self.regel.pk}/opnieuw/")
        self.assertEqual(resp.status_code, 405)
        self.assertFalse(ReceptMail.objects.for_tenant(self.tenant).exists())

    def test_zonder_login_naar_inloggen(self) -> None:
        resp = Client().post(f"/account/recept/{self.regel.pk}/opnieuw/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/login/", resp["Location"])
        self.assertFalse(ReceptMail.objects.for_tenant(self.tenant).exists())

    def test_knop_op_de_kaart(self) -> None:
        html = self.web.get("/account/bestellingen/").content.decode()
        self.assertIn(f"/account/recept/{self.regel.pk}/opnieuw/", html)
        self.assertIn("Mail Speltbrood, recept opnieuw", html)
