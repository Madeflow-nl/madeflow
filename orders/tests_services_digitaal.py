"""Servicetests voor ``orders.services.digitaal`` (recepten per mail, COMMIT_05)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.utils import timezone

from api.tests.test_webshop_order_digitaal import _DigitaalBase
from core.models import Tenant
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine, ReceptMail, ReceptMailSoort
from orders.services.digitaal import (
    ALLEEN_RECEPTEN_MELDING,
    CADEAU_MELDING,
    DAGGRENS_MELDING,
    DAGGRENS_PER_ADRES,
    EEN_PER_RECEPT_MELDING,
    KIES_DIGITAAL_MELDING,
    VASTE_BESTELLING_MELDING,
    digitaal_checkoutfout,
    digitaal_daggrensfout,
    digitaal_mandfout,
    recept_acties_vandaag,
    rond_digitaal_af,
)
from products.models import Product


class DigitaalMandfoutTests(_DigitaalBase):
    def test_alleen_recepten_digital_mag(self) -> None:
        self.assertIsNone(digitaal_mandfout(self.tenant, [(self.recept.pk, 1)], "digital"))

    def test_gemengd_bij_afhalen_mag(self) -> None:
        regels = [(self.product.pk, 2), (self.recept.pk, 1)]
        self.assertIsNone(digitaal_mandfout(self.tenant, regels, "pickup"))

    def test_brood_met_digital_mag_niet(self) -> None:
        regels = [(self.product.pk, 1), (self.recept.pk, 1)]
        self.assertEqual(digitaal_mandfout(self.tenant, regels, "digital"), ALLEEN_RECEPTEN_MELDING)

    def test_alleen_recept_bij_afhalen_mag_niet(self) -> None:
        regels = [(self.recept.pk, 1)]
        self.assertEqual(digitaal_mandfout(self.tenant, regels, "pickup"), KIES_DIGITAAL_MELDING)

    def test_recept_twee_keer_mag_niet(self) -> None:
        for regels in ([(self.recept.pk, 2)], [(self.recept.pk, 1), (self.recept.pk, 1)]):
            with self.subTest(regels=regels):
                self.assertEqual(
                    digitaal_mandfout(self.tenant, regels, "digital"), EEN_PER_RECEPT_MELDING
                )

    def test_recept_zonder_pdf_mag_niet(self) -> None:
        Product.objects.filter(pk=self.recept.pk).update(download_bestand="")
        melding = digitaal_mandfout(self.tenant, [(self.recept.pk, 1)], "digital")
        self.assertEqual(melding, "Speltbrood, recept is nu niet te bestellen.")

    def test_recept_van_andere_tenant_telt_niet_als_digitaal(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-dig")
        vreemd = self._recept("Vreemd", tenant=ander)
        melding = digitaal_mandfout(self.tenant, [(vreemd.pk, 1)], "digital")
        self.assertEqual(melding, ALLEEN_RECEPTEN_MELDING)


class DigitaalDaggrensTests(_DigitaalBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Thuisbakker", email="thuis@example.com"
        )

    def _digital_order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "fulfilment_type": "digital",
            "order_date": timezone.now(),
            "total": Decimal("0.00"),
            "total_tax": Decimal("0.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_telt_bestellingen_en_mail_opnieuw_van_vandaag(self) -> None:
        order = self._digital_order()
        self._digital_order(order_date=timezone.now() - timedelta(days=1))
        self._digital_order(status="cancelled")
        regel = OrderLine.objects.create(
            order=order,
            product=self.recept,
            quantity=1,
            unit_price=Decimal("0"),
            total_price=Decimal("0"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0.09"),
        )
        ReceptMail.objects.create(
            tenant=self.tenant,
            order_line=regel,
            email="thuis@example.com",
            soort=ReceptMailSoort.OPNIEUW,
        )
        self.assertEqual(recept_acties_vandaag(self.tenant, "Thuis@Example.com"), 2)

    def test_grens_bij_tien(self) -> None:
        for _ in range(DAGGRENS_PER_ADRES - 1):
            self._digital_order()
        self.assertIsNone(digitaal_daggrensfout(self.tenant, "thuis@example.com"))
        self._digital_order()
        self.assertEqual(digitaal_daggrensfout(self.tenant, "thuis@example.com"), DAGGRENS_MELDING)

    def test_andere_tenant_telt_niet_mee(self) -> None:
        for _ in range(DAGGRENS_PER_ADRES):
            self._digital_order()
        ander = Tenant.objects.create(name="Ander", slug="ander-grens")
        self.assertIsNone(digitaal_daggrensfout(ander, "thuis@example.com"))

    def test_checkoutfout_combineert_mand_en_grens(self) -> None:
        data = self._alleen_recept()
        self.assertIsNone(digitaal_checkoutfout(self.tenant, data))
        for _ in range(DAGGRENS_PER_ADRES):
            self._digital_order()
        self.assertEqual(digitaal_checkoutfout(self.tenant, data), DAGGRENS_MELDING)
        gemengd = self._gemengd()
        self.assertIsNone(digitaal_checkoutfout(self.tenant, gemengd))


class DigitaalCheckoutRegelTests(_DigitaalBase):
    def test_recept_niet_in_een_vaste_bestelling(self) -> None:
        data = {**self._gemengd(), "recurring_intent": {"frequency": "weekly"}}
        self.assertEqual(digitaal_checkoutfout(self.tenant, data), VASTE_BESTELLING_MELDING)
        zonder_recept = {**data, "lines": [{"product_id": self.product.pk, "quantity": 1}]}
        self.assertIsNone(digitaal_checkoutfout(self.tenant, zonder_recept))

    def test_alleen_recepten_zonder_cadeau_of_actiecode(self) -> None:
        for veld in ("gift_code", "gift_token", "promo_code"):
            with self.subTest(veld=veld):
                data = self._alleen_recept(**{veld: "WELKOM"})
                self.assertEqual(digitaal_checkoutfout(self.tenant, data), CADEAU_MELDING)
        gemengd = {**self._gemengd(), "promo_code": "WELKOM"}
        self.assertIsNone(digitaal_checkoutfout(self.tenant, gemengd))


class RondDigitaalAfTests(_DigitaalBase):
    """COMMIT_06: alleen recepten = geen factuur, geen bevestigingsmail, direct afgerond."""

    @patch("api.views.webshop_order.verify_turnstile", return_value=True)
    def _bestel(self, _mock: MagicMock) -> Order:
        mail.outbox.clear()
        # wants_invoice: zonder skip_auto_invoice zou hier een factuur van 0 ontstaan.
        data = self._alleen_recept(wants_invoice=True)
        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return Order.objects.get(order_number=resp.json()["order_number"])

    def test_afgerond_zonder_factuur(self) -> None:
        order = self._bestel()
        self.assertEqual(order.status, "completed")
        self.assertFalse(Invoice.objects.filter(orders=order).exists())
        self.assertEqual(
            list(order.status_logs.values_list("new_status", flat=True).order_by("pk")),
            ["pending", "processing", "completed"],
        )

    def test_factuurstap_wordt_overgeslagen(self) -> None:
        with patch(
            "orders.services.order_status.OrderStatusService._auto_create_invoice"
        ) as factuur:
            self._bestel()
        factuur.assert_not_called()

    def test_geen_bevestigingsmail_en_geen_bakkermail(self) -> None:
        self._bestel()
        onderwerpen = [m.subject for m in mail.outbox]
        self.assertFalse(
            [s for s in onderwerpen if "bevestig" in s.lower() or "nieuwe bestelling" in s.lower()],
            onderwerpen,
        )

    def test_idempotent_bij_tweede_aanroep(self) -> None:
        order = self._bestel()
        rond_digitaal_af(order)
        self.assertEqual(order.status_logs.count(), 3)

    def test_geen_effect_op_een_gewone_nul_order(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=Customer.objects.create(tenant=self.tenant, name="X", email="x@example.com"),
            status="pending",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        rond_digitaal_af(order)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
