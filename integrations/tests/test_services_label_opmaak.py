"""Verzend- en retourlabel in de huisstijl (integrations/services/label_opmaak.py)."""

from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from integrations.models import VervoerderKoppeling, Zending
from integrations.services.label_huisstijlvel import huisstijlvel
from integrations.services.label_opmaak import (
    huisstijl_van,
    liggend,
    retourvel,
    retourvel_voor,
)
from integrations.tasks import haal_label_taak
from orders.models import Order, OrderLine, Retour, RetourRegel, RetourStatus
from products.models import Product

MEDIA = tempfile.mkdtemp()


def myparcel_achtig_label(postnl: tuple[float, float] = (212.6, 218.3)) -> bytes:
    """Zoals MyParcel: staand A6, de inhoud als template (form XObject) gedraaid erop gezet.

    De ankers staan waar MyParcel ze in zijn template zet; geen klantdata.
    """
    buffer = BytesIO()
    breedte, hoogte = 297.66, 420.94
    c = Canvas(buffer, pagesize=(breedte, hoogte))
    c.beginForm("TPL0", 0, 0, hoogte, breedte)  # liggend template, eigen BBox
    c.setFont("Helvetica", 9)
    c.drawString(25, 277.8, "T-9")
    c.drawString(147.4, 277.8, "Verzonden via MyParcel.nl")
    c.drawString(354.3, 277.8, "Franco")
    c.drawString(*postnl, "POSTNL")
    c.drawString(136.1, 19.9, "*3SMYPA000000000*")
    c.endForm()
    c.transform(0, -1, 1, 0, 0, hoogte)
    c.doForm("TPL0")
    c.showPage()
    c.save()
    return buffer.getvalue()


def tekst(pdf: bytes) -> str:
    return " ".join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)


@override_settings(MEDIA_ROOT=MEDIA)
class LabelOpmaakTests(MadeFlowTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.company_name = "Bakkerij Proef"
        self.tenant.company_address = "Dorpsstraat 1"
        self.tenant.company_postcode = "1234 AB"
        self.tenant.company_city = "Ergens"
        self.tenant.save()
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            shipping_name="Iris Proef",
            status="completed",
            order_number="T-9",
        )

    def _zending(self, **velden: object) -> Zending:
        return Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="T-9",
            extern_id="NEP-T-9",
            **velden,
        )

    def test_huisstijl_uit_tenant_en_brandkit(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.label_sier = "tak"
        kit.save()
        stijl = huisstijl_van(self.tenant)
        self.assertEqual(
            (stijl.naam, stijl.adres, stijl.plaats, stijl.sier),
            ("Bakkerij Proef", "Dorpsstraat 1", "1234 AB Ergens", "tak"),
        )
        self.assertIsNone(stijl.logo)

    def test_huisstijl_valt_terug_op_de_tenantnaam(self) -> None:
        self.tenant.company_name = ""
        self.tenant.save()
        self.assertEqual(huisstijl_van(self.tenant).naam, self.tenant.name)

    def test_kapotte_pdf_blijft_origineel(self) -> None:
        kapot = b"%PDF-1.4 kapot"
        self.assertEqual(retourvel(kapot, tenant=self.tenant, ordernummer="y", regels=[]), kapot)

    def test_lange_naam_past_in_de_kolom(self) -> None:
        naam = "Maria Antonia van Oldenbarnevelt-Schimmelpenninck"
        uit = huisstijlvel(
            myparcel_achtig_label(),
            stijl=huisstijl_van(self.tenant),
            ontvanger=naam,
            ordernummer="T-9",
            versiering=None,
            opgemaakt=False,
        )
        self.assertIn(naam[:28], tekst(uit))

    def test_staand_label_komt_liggend_op_het_retourvel(self) -> None:
        self.assertEqual(liggend(297.66, 420.94), (420.94, 297.66, True))
        self.assertEqual(liggend(420.0, 297.0), (420.0, 297.0, False))

    def test_retourvel_is_a4_met_label_stappen_en_regels(self) -> None:
        uit = retourvel(
            myparcel_achtig_label(),
            tenant=self.tenant,
            ordernummer="T-9",
            regels=["1x Koffie"],
        )
        pagina = PdfReader(BytesIO(uit)).pages[0]
        self.assertAlmostEqual(float(pagina.mediabox.height), 841.89, places=0)
        inhoud = tekst(uit)
        for woord in ("Je retourlabel", "#T-9", "Inleveren", "1x Koffie", "*3SMYPA000000000*"):
            self.assertIn(woord, inhoud)

    def test_taak_slaat_het_kale_label_op(self) -> None:
        zending = self._zending(status="aangevraagd")
        with patch(
            "integrations.vervoerders.nep.NepAdapter.haal_label",
            return_value=myparcel_achtig_label(),
        ):
            haal_label_taak(self.tenant.pk, zending.pk)
        zending.refresh_from_db()
        self.assertFalse(zending.opgemaakt)
        with zending.label_pdf.open("rb") as bestand:
            inhoud = tekst(bestand.read())
        self.assertNotIn("VOOR", inhoud)
        self.assertIn("POSTNL", inhoud)

    def test_retourvel_voor_zet_de_retourregels_erop(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("4"),
            total_price=Decimal("8"),
        )
        retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, reden="x", status=RetourStatus.BETAALD
        )
        RetourRegel.objects.create(retour=retour, orderregel=regel, aantal=2)
        self.assertIn("2x Koffie", tekst(retourvel_voor(myparcel_achtig_label(), retour)))
