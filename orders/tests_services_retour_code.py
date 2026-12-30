"""Gratis retourcode van de bakker (COMMIT_29)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine, RetourCode, RetourStatus
from orders.services.retour_aanmelden import RetourGeweigerd, meld_retour_aan
from orders.services.retour_code import maak_retourcode
from orders.services.retourcode import nieuwe_retourcode, normaliseer_retourcode, retourcode_digest
from orders.tests_retour_helpers import maak_heen_zending
from products.models import Product


def _html() -> str:
    """HTML-deel van de laatst verstuurde mail."""
    bericht = mail.outbox[-1]
    assert isinstance(bericht, EmailMultiAlternatives)
    return str(bericht.alternatives[0][0])


class RetourCodeTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.order = self._order()
        maak_heen_zending(self.tenant, self.order)
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("8"),
            total_price=Decimal("8"),
        )

    def _order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
        )
        order.set_tracking_token()
        order.save()
        return order

    def test_alleen_digest_30_dagen_en_mail(self) -> None:
        code = maak_retourcode(self.order, "Sorry, verkeerde maling.", self.user)
        retourcode = RetourCode.objects.for_tenant(self.tenant).get()
        self.assertEqual(retourcode.code_digest, retourcode_digest(self.tenant, code))
        self.assertNotIn(code, str(retourcode.__dict__))
        self.assertEqual(retourcode.geldig_tot, timezone.now() + timedelta(days=30))
        self.assertEqual(len(mail.outbox), 1)
        html = _html()
        self.assertIn(code, html)
        self.assertIn(f"#retourcode={code}", html)
        self.assertNotIn("?retourcode", html)
        log = ActivityLog.objects.get(action="webshop_retourcode_verstuurd")
        self.assertNotIn(code, str(log.changes))

    def test_code_werkt_bij_aanmelden_een_keer(self) -> None:
        code = maak_retourcode(self.order, "Sorry.", self.user)
        retour = meld_retour_aan(
            self.tenant, str(self.order.tracking_token), [(self.regel.pk, 1)], "x", code=code
        )
        self.assertTrue(retour.gratis)
        self.assertEqual(retour.status, RetourStatus.BETAALD)
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(
                self.tenant, str(self.order.tracking_token), [(self.regel.pk, 1)], "x", code=code
            )

    def test_code_van_andere_order_of_verlopen(self) -> None:
        ander = self._order()
        maak_heen_zending(self.tenant, ander)
        code = maak_retourcode(ander, "Sorry.", self.user)
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(
                self.tenant, str(self.order.tracking_token), [(self.regel.pk, 1)], "x", code=code
            )
        eigen = maak_retourcode(self.order, "Sorry.", self.user)
        RetourCode.objects.for_tenant(self.tenant).update(
            geldig_tot=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(
                self.tenant, str(self.order.tracking_token), [(self.regel.pk, 1)], "x", code=eigen
            )

    def test_nieuwe_code_maakt_vorige_ongeldig(self) -> None:
        eerste = maak_retourcode(self.order, "Sorry.", self.user)
        maak_retourcode(self.order, "Nog een keer.", self.user)
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(
                self.tenant, str(self.order.tracking_token), [(self.regel.pk, 1)], "x", code=eerste
            )

    def test_weigeringen(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="processing")
        self.order.refresh_from_db()
        with self.assertRaisesMessage(RetourGeweigerd, "verzonden"):
            maak_retourcode(self.order, "x", self.user)
        Order.objects.filter(pk=self.order.pk).update(status="completed")
        self.order.refresh_from_db()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.order.customer.refresh_from_db()
        with self.assertRaisesMessage(RetourGeweigerd, "e-mailadres"):
            maak_retourcode(self.order, "x", self.user)
        self.assertFalse(RetourCode.objects.exists())

    def test_mail_mislukt_rolt_terug(self) -> None:
        with patch("orders.services.retour_code._mail_code", side_effect=OSError("smtp")):
            with self.assertRaisesMessage(RetourGeweigerd, "niet verstuurd"):
                maak_retourcode(self.order, "x", self.user)
        self.assertFalse(RetourCode.objects.exists())

    def test_bericht_escaped(self) -> None:
        maak_retourcode(self.order, "<script>alert(1)</script>", self.user)
        html = _html()
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_generator(self) -> None:
        code = nieuwe_retourcode()
        self.assertRegex(code, r"^[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$")
        self.assertEqual(normaliseer_retourcode(code), code.replace("-", ""))

    def test_view_en_tenant_isolatie(self) -> None:
        url = f"/orders/{self.order.pk}/retourcode/"
        response = self.client.post(url, {"bericht": "Sorry."}, follow=True)
        self.assertContains(response, "gratis retourcode")
        self.assertEqual(RetourCode.objects.for_tenant(self.tenant).count(), 1)
        self.assertIn(self.other_client.post(url, {"bericht": "x"}).status_code, (403, 404))
        self.assertEqual(RetourCode.objects.for_tenant(self.tenant).count(), 1)

    def test_geen_code_zonder_verzending_via_koppeling(self) -> None:
        from integrations.models import VervoerderKoppeling

        VervoerderKoppeling.objects.for_tenant(self.tenant).update(is_active=False)
        with self.assertRaisesMessage(RetourGeweigerd, "niet via de verzendkoppeling"):
            maak_retourcode(self.order, "Sorry.", self.user)
        response = self.client.get(f"/orders/{self.order.pk}/")
        self.assertNotContains(response, "Gratis retour sturen")


class RetourGratisMakenTests(RetourCodeTests):
    """Besluit 8 okt (1a): een lopende retour na een herroeping gratis maken."""

    def _retour(self, **velden: object) -> object:
        from orders.models import Retour

        return Retour.objects.create(tenant=self.tenant, order=self.order, **velden)

    def test_lopende_retour_wordt_gratis_en_label_gepland(self) -> None:
        from orders.models import Retour
        from orders.services.retour_code import maak_retour_gratis

        retour = self._retour()
        with (
            patch("integrations.tasks.maak_retourlabel_taak.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            maak_retour_gratis(retour, self.user)  # type: ignore[arg-type]
        vers = Retour.objects.for_tenant(self.tenant).get(pk=retour.pk)  # type: ignore[attr-defined]
        self.assertTrue(vers.gratis)
        self.assertEqual(vers.status, RetourStatus.BETAALD)
        delay.assert_called_once_with(self.tenant.pk, vers.pk)
        self.assertTrue(ActivityLog.objects.filter(action="retour_gratis_gemaakt").exists())

    def test_al_betaald_of_gratis_geweigerd(self) -> None:
        from orders.services.retour_code import maak_retour_gratis

        for velden in ({"status": RetourStatus.BETAALD}, {"gratis": True}):
            with self.subTest(velden=velden), self.assertRaises(RetourGeweigerd):
                maak_retour_gratis(self._retour(**velden), self.user)  # type: ignore[arg-type]

    def test_view_eigenaar_en_andere_bakker_geweigerd(self) -> None:
        from django.urls import reverse

        retour = self._retour()
        url = reverse("orders:retour_gratis_maken", args=[self.order.pk, retour.pk])  # type: ignore[attr-defined]
        with patch("integrations.tasks.maak_retourlabel_taak.delay"):
            self.assertEqual(self.client.post(url).status_code, 302)
        self.assertIn(self.other_client.post(url).status_code, (403, 404))  # andere bakker: nooit


class LabelBetaaldMaarGratisTests(RetourCodeTests):
    def test_betaling_na_gratis_geeft_melding(self) -> None:
        from alerts.models import Alert
        from orders.models import Retour
        from orders.services.retour_label import _maak_labelorder, na_labelbetaling

        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        labelorder = _maak_labelorder(retour)
        Retour.objects.filter(pk=retour.pk).update(
            labelorder=labelorder, gratis=True, status=RetourStatus.BETAALD
        )
        with patch("integrations.tasks.maak_retourlabel_taak.delay") as delay:
            na_labelbetaling(labelorder)
        delay.assert_not_called()
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="retourlabel_dubbel_betaald"
            ).exists()
        )
        self.assertTrue(
            ActivityLog.objects.filter(action="retourlabel_betaald_maar_gratis").exists()
        )
