"""A5-huisstijlvel: plaatsing, vrije PostNL-vlakken, fail-safe (integrations/services/label_huisstijlvel.py)."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

import pypdfium2 as pdfium
from django.utils import timezone
from PIL import Image
from pypdf import PdfReader, PdfWriter

from core.test_base import MadeFlowTestCase
from integrations.models import VervoerderKoppeling, Zending
from integrations.services.label_huisstijlvel import (
    A5_B,
    A5_H,
    VRIJ_IN_LABEL,
    huisstijlvel,
    huisstijlvel_voor,
    kaal_op_a5,
    label_rechthoek,
    naar_vel,
)
from integrations.services.label_opmaak import MM, WIT, Huisstijl
from integrations.tests.test_services_label_opmaak import myparcel_achtig_label
from orders.models import Order

GOUD = (204, 188, 131)
SCHAAL = 2.0

STIJL = Huisstijl(
    naam="Bakkerij Proef",
    adres="Dorpsstraat 1",
    plaats="1234 AB Ergens",
    website="",
    logo=None,
    kleur="#ccbc83",
    kleur_tekst_accent="#7b6d3d",
    kleur_tekst="#393422",
    kleur_zacht="#787054",
    sier="tak",
)


def gouden_png() -> bytes:
    """Een versiering die het hele vel bedekt: het zwaarste geval voor het PostNL-deel."""
    uit = BytesIO()
    Image.new("RGBA", (420, 595), (*GOUD, 255)).save(uit, format="PNG")
    return uit.getvalue()


def vel(**kwargs: object) -> bytes:
    opties: dict[str, object] = {
        "stijl": STIJL,
        "ontvanger": "Jan Jansen",
        "ordernummer": "TEST-1",
        "versiering": gouden_png(),
        "opgemaakt": False,
    }
    opties.update(kwargs)
    label = opties.pop("label", myparcel_achtig_label())
    return huisstijlvel(label, **opties)  # type: ignore[arg-type]


def render(pdf: bytes, pagina: int = 0) -> Image.Image:
    beeld: Image.Image = (
        pdfium.PdfDocument(pdf)[pagina].render(scale=SCHAAL).to_pil().convert("RGB")
    )
    return beeld


def is_goud(beeld: Image.Image, x_pt: float, y_pt: float) -> bool:
    """Pixel op (x, y) in pt vanaf linksonder van het vel."""
    pixel = beeld.getpixel((int(x_pt * SCHAAL), int((A5_H - y_pt) * SCHAAL)))
    assert isinstance(pixel, tuple)
    r, g, b = int(pixel[0]), int(pixel[1]), int(pixel[2])
    return abs(r - GOUD[0]) < 12 and abs(g - GOUD[1]) < 12 and abs(b - GOUD[2]) < 12


def midden_label(x_mm: float, y_mm: float) -> tuple[float, float]:
    """Een punt in het label (liggend, mm vanaf linksboven) als pt op het vel."""
    links, onder, b, h = naar_vel(x_mm, y_mm, x_mm + 1, y_mm + 1)
    return links + b / 2, onder + h / 2


class HuisstijlvelTests(MadeFlowTestCase):
    def test_a5_met_een_vel_per_collo(self) -> None:
        twee = PdfWriter()
        for _ in range(2):
            twee.add_page(PdfReader(BytesIO(myparcel_achtig_label())).pages[0])
        uit = BytesIO()
        twee.write(uit)
        pdf = vel(label=uit.getvalue())
        paginas = PdfReader(BytesIO(pdf)).pages
        self.assertEqual(len(paginas), 2)
        for p in paginas:
            self.assertAlmostEqual(float(p.mediabox.width), A5_B, places=0)
            self.assertAlmostEqual(float(p.mediabox.height), A5_H, places=0)

    def test_versiering_op_de_rand_van_het_vel(self) -> None:
        beeld = render(vel())
        self.assertTrue(is_goud(beeld, 5 * MM, 5 * MM))
        self.assertTrue(is_goud(beeld, A5_B / 2, A5_H - 5 * MM))

    def test_postnl_deel_blijft_vrij_ook_onder_een_volle_versiering(self) -> None:
        beeld = render(vel())
        for x_mm, y_mm in ((40, 90), (100, 90), (100, 50), (130, 40), (125, 10)):
            with self.subTest(punt=(x_mm, y_mm)):
                self.assertFalse(is_goud(beeld, *midden_label(x_mm, y_mm)))

    def test_versiering_mag_over_het_eigen_blok(self) -> None:
        beeld = render(vel())
        self.assertTrue(is_goud(beeld, *midden_label(3, 68)))

    def test_eigen_blok_met_naam_van_de_ontvanger(self) -> None:
        tekst = PdfReader(BytesIO(vel(versiering=None))).pages[0].extract_text()
        self.assertIn("Jan Jansen", tekst)

    def test_al_opgemaakt_label_zonder_blok_en_zonder_versiering(self) -> None:
        pdf = vel(opgemaakt=True)
        self.assertFalse(is_goud(render(pdf), 5 * MM, 5 * MM))
        self.assertNotIn("Jan Jansen", PdfReader(BytesIO(pdf)).pages[0].extract_text())

    def test_onbekende_layout_kaal_op_a5(self) -> None:
        pdf = vel(label=myparcel_achtig_label(postnl=(150.0, 150.0)))
        pagina = PdfReader(BytesIO(pdf)).pages[0]
        self.assertAlmostEqual(float(pagina.mediabox.height), A5_H, places=0)
        self.assertFalse(is_goud(render(pdf), 5 * MM, 5 * MM))
        self.assertNotIn("Jan Jansen", pagina.extract_text())

    def test_kapotte_versiering_geeft_kaal_label_op_a5(self) -> None:
        pdf = vel(versiering=b"\x89PNG kapot")
        pagina = PdfReader(BytesIO(pdf)).pages[0]
        self.assertAlmostEqual(float(pagina.mediabox.width), A5_B, places=0)
        self.assertIn("POSTNL", pagina.extract_text())

    def test_kapot_label_blijft_het_label(self) -> None:
        self.assertEqual(kaal_op_a5(b"geen pdf"), b"geen pdf")

    def test_vrije_vlakken_dekken_precies_het_witte_blok(self) -> None:
        """Zonder overlap (even-oneven clip), samen hetzelfde vlak als ``WIT``."""
        kop, kolom = VRIJ_IN_LABEL
        self.assertEqual(kop, WIT[0])
        self.assertEqual((kolom[0], kolom[2], kolom[3]), (WIT[1][0], WIT[1][2], WIT[1][3]))
        self.assertEqual(kolom[1], kop[3])

    def test_label_staat_in_het_midden_van_het_vel(self) -> None:
        x, y, b, h = label_rechthoek()
        self.assertAlmostEqual(x * 2 + b, A5_B, places=1)
        self.assertAlmostEqual(y * 2 + h, A5_H, places=1)


class HuisstijlvelVoorZendingTests(MadeFlowTestCase):
    def test_naam_en_ordernummer_uit_de_zending(self) -> None:
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            shipping_name="Iris Proef",
            order_number="T-9",
        )
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="T-9",
            extern_id="NEP-T-9",
        )
        pdf = huisstijlvel_voor(myparcel_achtig_label(), zending, None)
        tekst = PdfReader(BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("Iris Proef", tekst)
        self.assertIn("#T-9", tekst)
