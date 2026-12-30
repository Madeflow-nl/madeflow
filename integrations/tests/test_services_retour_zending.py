"""Retourzending, label en mail na betaling (COMMIT_26b)."""

from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from integrations.services.retour_zending import maak_retourlabel, plan_retourlabel
from integrations.tasks import maak_retourlabel_taak
from integrations.vervoerders.base import VervoerderFout, VervoerderTijdelijkeFout
from orders.models import Order, OrderLine, Retour, RetourRegel, RetourStatus
from products.models import Product

MEDIA = tempfile.mkdtemp()
ENQUEUE = "notifications.email_queue.enqueue.enqueue"


@override_settings(MEDIA_ROOT=MEDIA)
class RetourZendingTests(TwoTenantTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        super().setUp()
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
            order_number="T-9",
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("8"),
            total_price=Decimal("8"),
        )
        self.heen = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="T-9",
            extern_id="NEP-T-9",
            status="bezorgd",
        )
        self.retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, reden="x", status=RetourStatus.BETAALD
        )
        RetourRegel.objects.create(retour=self.retour, orderregel=regel, aantal=1)

    def test_label_en_mail_een_keer(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            uitkomst = maak_retourlabel(self.tenant.pk, self.retour.pk)
        self.assertEqual(uitkomst, "label_verstuurd")
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.LABEL_VERSTUURD)
        zending = self.retour.zending
        assert zending is not None
        self.assertEqual((zending.richting, zending.status), ("retour", "label_gemaakt"))
        self.assertRegex(zending.label_pdf.name, r"retourlabel-T-9-R\d+-[0-9a-f]{32}\.pdf$")
        self.assertEqual(
            enqueue.call_args.kwargs["idempotency_key"], f"retour-label-{self.retour.pk}"
        )
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "retour_label")
        with patch(ENQUEUE) as tweede, self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "niets")
        tweede.assert_not_called()
        self.assertEqual(
            Zending.objects.for_tenant(self.tenant).filter(richting="retour").count(), 1
        )

    def test_parent_is_heen_zending(self) -> None:
        with (
            patch("integrations.vervoerders.nep.NepAdapter.maak_retour", autospec=True) as retour,
            patch(ENQUEUE),
        ):
            retour.side_effect = VervoerderFout("stop")
            maak_retourlabel(self.tenant.pk, self.retour.pk)
        self.assertEqual(retour.call_args.args[1].parent_extern_id, "NEP-T-9")

    def test_geen_heen_zending_stopt(self) -> None:
        Zending.objects.filter(pk=self.heen.pk).update(extern_id="")
        self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "geen_heen_zending")
        self.retour.refresh_from_db()
        self.assertEqual((self.retour.status, self.retour.zending_id), (RetourStatus.BETAALD, None))

    def test_blijvende_fout_geen_mail(self) -> None:
        with (
            patch(
                "integrations.vervoerders.nep.NepAdapter.maak_retour",
                side_effect=VervoerderFout("Nee."),
            ),
            patch(ENQUEUE) as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "fout")
        enqueue.assert_not_called()
        self.retour.refresh_from_db()
        assert self.retour.zending is not None
        self.assertEqual(
            (self.retour.status, self.retour.zending.status), (RetourStatus.BETAALD, "fout")
        )

    def test_tijdelijke_fout_retry(self) -> None:
        with patch(
            "integrations.vervoerders.nep.NepAdapter.maak_retour",
            side_effect=VervoerderTijdelijkeFout("x"),
        ):
            with self.assertRaises(VervoerderTijdelijkeFout):
                maak_retourlabel(self.tenant.pk, self.retour.pk)
        self.assertIn(VervoerderTijdelijkeFout, maak_retourlabel_taak.autoretry_for)

    def test_niet_betaald_of_andere_tenant_niets(self) -> None:
        self.assertEqual(maak_retourlabel(self.other_tenant.pk, self.retour.pk), "niets")
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.AANGEMELD)
        self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "niets")

    def test_plan_retourlabel(self) -> None:
        with (
            patch.object(maak_retourlabel_taak, "delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            plan_retourlabel(self.retour)
        delay.assert_called_once_with(self.tenant.pk, self.retour.pk)

    def test_mail_renderer_met_bijlage(self) -> None:
        from notifications.email_queue._renderers_retour import render_retour_label

        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            maak_retourlabel(self.tenant.pk, self.retour.pk)
        subject, html, plain, _from, bijlage = render_retour_label(
            self.tenant.pk, {"retour_id": self.retour.pk}
        )
        self.assertIn("retourlabel", subject.lower())
        self.assertIn("1x Koffie", html)
        self.assertEqual(bijlage[0], "retourlabel-T-9.pdf")
        self.assertTrue(bijlage[1].startswith(b"%PDF"))
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            render_retour_label(self.other_tenant.pk, {"retour_id": self.retour.pk})

    def test_opnieuw_na_fout_en_zichtbaar_voor_bakker(self) -> None:
        from integrations.services.retour_zending import opnieuw_retourlabel
        from orders.services.retour_aanmelden import RetourGeweigerd

        with (
            patch(
                "integrations.vervoerders.nep.NepAdapter.maak_retour",
                side_effect=VervoerderFout("Adres onbekend."),
            ),
            patch(ENQUEUE),
        ):
            maak_retourlabel(self.tenant.pk, self.retour.pk)
        response = self.client.get(f"/orders/{self.order.pk}/")
        self.assertContains(response, "Retourlabel mislukt: Adres onbekend.")
        self.assertContains(response, "Label opnieuw aanvragen")
        with (
            patch.object(maak_retourlabel_taak, "delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = self.client.post(
                f"/orders/{self.order.pk}/retour/{self.retour.pk}/label-opnieuw/"
            )
        self.assertEqual(response.status_code, 302)
        delay.assert_called_once_with(self.tenant.pk, self.retour.pk)
        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "label_verstuurd")
        self.retour.refresh_from_db()
        with self.assertRaises(RetourGeweigerd):
            opnieuw_retourlabel(self.retour, self.user)

    def test_ontkoppeld_is_nette_fout(self) -> None:
        VervoerderKoppeling.objects.filter(pk=self.koppeling.pk).update(is_active=False)
        with patch(ENQUEUE) as enqueue:
            self.assertEqual(maak_retourlabel(self.tenant.pk, self.retour.pk), "fout")
        enqueue.assert_not_called()
        self.retour.refresh_from_db()
        assert self.retour.zending is not None
        self.assertEqual(self.retour.zending.status, "fout")
        self.assertIn("staat uit", self.retour.zending.fout_melding)

    def test_retour_krijgt_eigen_referentie(self) -> None:
        with (
            patch("integrations.vervoerders.nep.NepAdapter.maak_retour", autospec=True) as retour,
            patch(ENQUEUE),
        ):
            retour.side_effect = VervoerderFout("stop")
            maak_retourlabel(self.tenant.pk, self.retour.pk)
        self.assertEqual(retour.call_args.args[1].referentie, f"T-9-R{self.retour.pk}")

    def test_laatste_poging_mislukt_wordt_zichtbaar(self) -> None:
        from integrations.services.retour_zending import (
            label_opnieuw_mogelijk,
            zet_retourlabel_mislukt,
        )

        with patch(
            "integrations.vervoerders.nep.NepAdapter.haal_label",
            side_effect=VervoerderTijdelijkeFout("traag"),
        ):
            with self.assertRaises(VervoerderTijdelijkeFout):
                maak_retourlabel(self.tenant.pk, self.retour.pk)
        self.retour.refresh_from_db()
        assert self.retour.zending is not None
        self.assertFalse(label_opnieuw_mogelijk(self.retour))  # net aangevraagd: nog even geduld
        zet_retourlabel_mislukt(self.tenant.pk, self.retour.pk, "De vervoerder reageerde niet.")
        self.retour.refresh_from_db()
        assert self.retour.zending is not None
        self.assertEqual(self.retour.zending.status, "fout")
        self.assertTrue(label_opnieuw_mogelijk(self.retour))

    def test_taak_zet_fout_na_laatste_retry(self) -> None:
        with (
            patch(
                "integrations.services.retour_zending.maak_retourlabel",
                side_effect=VervoerderTijdelijkeFout("x"),
            ),
            patch("integrations.services.retour_zending.zet_retourlabel_mislukt") as mislukt,
        ):
            maak_retourlabel_taak.apply(
                args=(self.tenant.pk, self.retour.pk), retries=maak_retourlabel_taak.max_retries
            )
        mislukt.assert_called_once()
