"""Recept-mails: een mail per digitale regel met de pdf als bijlage (COMMIT_07).

Zie docs/features/digitale-download.md. ``enqueue`` wordt gepatcht (de queue zelf
is elders getest); de renderer wordt los aangeroepen voor bijlage en tenant-grens.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.utils import timezone

from api.tests.test_webshop_order_digitaal import PDF, _DigitaalBase
from core.models import ActivityLog, Tenant
from customers.models import Customer
from notifications.email_queue._renderers_recept import _recept_titel, render_recept_download
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderCreatedVia, OrderLine, ReceptMail
from orders.services.order_status import OrderStatusService
from orders.services.recept_mail import (
    mail_recept_opnieuw,
    verstuur_recept_mails,
    zet_recepten_op_de_kaarten,
)
from products.models import Product
from products.services.download_voorbeeld import maak_download_voorbeeld
from products.tests.test_services_download_voorbeeld import _echte_pdf

ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class _ReceptMailBase(_DigitaalBase):
    def setUp(self) -> None:
        super().setUp()
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Anne de Bakker", email="anne@example.com"
        )

    def _order(
        self, producten: list[Product], status: str = "processing", fulfilment_type: str = "digital"
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.klant,
            status=status,
            fulfilment_type=fulfilment_type,
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        for product in producten:
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("0"),
                total_price=Decimal("0"),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0.09"),
            )
        return order

    def _mail(self, order: Order) -> MagicMock:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            verstuur_recept_mails(order)
        return enqueue


class ReceptMailTests(_ReceptMailBase):
    def test_een_mail_per_recept(self) -> None:
        tweede = self._recept("Masteluin, recept")
        order = self._order([self.recept, tweede])
        enqueue = self._mail(order)
        self.assertEqual(enqueue.call_count, 2)
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "recept_download")
        self.assertEqual(kwargs["recipient"], "anne@example.com")
        self.assertEqual(ReceptMail.objects.for_tenant(self.tenant).count(), 2)
        self.assertEqual(
            ActivityLog.objects.filter(tenant=self.tenant, action="recept_gemaild").count(), 2
        )

    def test_tweede_keer_niets_dubbel(self) -> None:
        order = self._order([self.recept])
        self._mail(order)
        enqueue = self._mail(order)
        enqueue.assert_not_called()
        self.assertEqual(ReceptMail.objects.for_tenant(self.tenant).count(), 1)

    def test_onbetaald_of_geannuleerd_geen_mail(self) -> None:
        for status in ("pending", "cancelled", "failed"):
            with self.subTest(status=status):
                self._mail(self._order([self.recept], status=status)).assert_not_called()

    def test_recept_zonder_pdf_wordt_overgeslagen(self) -> None:
        zonder = Product.objects.create(
            name="Leeg", tenant=self.tenant, is_active=True, is_digitaal=True
        )
        order = self._order([self.recept, zonder])
        self.assertEqual(self._mail(order).call_count, 1)

    def test_demo_tenant_mailt_niet(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self._mail(self._order([self.recept])).assert_not_called()

    def test_gemengd_mailt_pas_na_verwerken(self) -> None:
        order = self._order([self.product, self.recept], status="pending", fulfilment_type="pickup")
        order.payment_method = "cod"
        order.save(update_fields=["payment_method"])
        # Zonder on_commit uit te voeren: de bevestigingsmail van de gemengde order
        # gaat via een eigen weg; hier telt dat het recept is vastgelegd voor de queue.
        self.assertFalse(ReceptMail.objects.for_tenant(self.tenant).exists())
        OrderStatusService().transition(order, "processing", via="system")
        mail = ReceptMail.objects.for_tenant(self.tenant).get()
        self.assertEqual(mail.order_line.product, self.recept)

    def test_levering_van_vaste_bestelling_mailt_niet(self) -> None:
        order = self._order([self.recept])
        order.created_via = OrderCreatedVia.RECURRING_CRON
        order.save(update_fields=["created_via"])
        self._mail(order).assert_not_called()

    def test_gesplitste_order_mailt_niet_nog_een_keer(self) -> None:
        ouder = self._order([self.recept])
        self._mail(ouder)
        kind = self._order([self.recept, self._recept("Masteluin, recept")])
        kind.split_parent = ouder
        kind.save(update_fields=["split_parent"])
        enqueue = self._mail(kind)
        self.assertEqual(enqueue.call_count, 1)  # alleen het recept dat nog niet gemaild was

    def test_gesplitste_ouder_mailt_niet_na_betaling(self) -> None:
        ouder = self._order([self.recept])
        ouder.is_split_parent = True
        ouder.save(update_fields=["is_split_parent"])
        self._mail(ouder).assert_not_called()

    def test_geregistreerd(self) -> None:
        self.assertIs(MAIL_TYPE_REGISTRY["recept_download"], render_recept_download)


class ReceptRendererTests(_DigitaalBase):
    def _regel(self) -> OrderLine:
        klant = Customer.objects.create(tenant=self.tenant, name="Anne", email="anne@example.com")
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

    def test_onderwerp_en_bijlage_met_schone_naam(self) -> None:
        regel = self._regel()
        onderwerp, html, _plain, _van, bijlage = render_recept_download(
            self.tenant.pk, {"order_line_id": regel.pk}
        )
        self.assertEqual(onderwerp, "Je recept: Speltbrood")
        self.assertIn("Download het recept (pdf)", html)
        self.assertIn(f"{self.recept.download_bestand.url}", html)
        self.assertEqual(bijlage, ("speltbrood-recept.pdf", PDF, "application/pdf"))

    def test_voorbeeld_van_het_blad_als_het_er_is(self) -> None:
        regel = self._regel()
        _o, html, *_r = render_recept_download(self.tenant.pk, {"order_line_id": regel.pk})
        self.assertNotIn("Zo ziet het blad eruit", html)
        self.recept.download_bestand.save("echt.pdf", ContentFile(_echte_pdf()), save=True)
        maak_download_voorbeeld(self.recept)
        _o, html, *_r = render_recept_download(self.tenant.pk, {"order_line_id": regel.pk})
        self.assertIn("Zo ziet het blad eruit", html)
        self.assertIn("-voorbeeld.jpg", html)

    def test_kop_zonder_recept_achtervoegsel(self) -> None:
        self.assertEqual(_recept_titel("Speltbrood, recept"), "Speltbrood")
        self.assertEqual(_recept_titel("Desem opstarten"), "Desem opstarten")

    def test_regel_van_andere_tenant_geeft_geen_mail(self) -> None:
        regel = self._regel()
        ander = Tenant.objects.create(name="Ander", slug="ander-recept")
        with self.assertRaises(MailgunPermanent):
            render_recept_download(ander.pk, {"order_line_id": regel.pk})

    def test_zonder_pdf_geen_mail(self) -> None:
        regel = self._regel()
        self.recept.download_bestand.save("x.pdf", ContentFile(b""), save=False)
        Product.objects.filter(pk=self.recept.pk).update(download_bestand="")
        with self.assertRaises(MailgunPermanent):
            render_recept_download(self.tenant.pk, {"order_line_id": regel.pk})

    def test_te_grote_pdf_geen_mail(self) -> None:
        regel = self._regel()
        with (
            patch("core.validators.MAX_DOWNLOAD_BYTES", 3),
            self.assertRaises(MailgunPermanent),
        ):
            render_recept_download(self.tenant.pk, {"order_line_id": regel.pk})


class ReceptOpKaartEnOpnieuwTests(_ReceptMailBase):
    """Servicekant van "Mail opnieuw"; de view-tests staan in shop/tests_recept_opnieuw.py."""

    def test_recepten_op_de_kaarten_in_een_query(self) -> None:
        order = self._order([self.recept, self.product])
        kaart = SimpleNamespace(order=order, recept_regels=[])
        with self.assertNumQueries(1):
            zet_recepten_op_de_kaarten([kaart], self.tenant)
        self.assertEqual([r.product for r in kaart.recept_regels], [self.recept])

    def test_opnieuw_alleen_voor_eigen_regel(self) -> None:
        order = self._order([self.recept])
        regel = order.lines.get()
        ander = Customer.objects.create(tenant=self.tenant, name="Bob", email="bob@example.com")
        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            gelukt, _ = mail_recept_opnieuw(
                tenant=self.tenant, customer=ander, regel_id=regel.pk, actor=None
            )
            self.assertFalse(gelukt)
            gelukt, _ = mail_recept_opnieuw(
                tenant=self.tenant, customer=self.klant, regel_id=regel.pk, actor=None
            )
        self.assertTrue(gelukt)


class ReceptMailQueueFoutTests(_ReceptMailBase):
    def test_queuefout_blokkeert_de_bestelling_niet(self) -> None:
        order = self._order([self.recept])
        with (
            patch(ENQUEUE, side_effect=RuntimeError("broker weg")),
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(verstuur_recept_mails(order), 1)
        self.assertEqual(ReceptMail.objects.for_tenant(self.tenant).count(), 1)
