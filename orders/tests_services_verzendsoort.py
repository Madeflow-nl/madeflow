"""Tabeltests voor de rekenregel verzendsoort (pure functie, geen DB).

KRS-getallen: max 2000 g, drempel EUR 75, koffie 250 g N=2, zaden 250 g N=3,
meel 1 kg past niet, bakpoeder 400 g N=6.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from orders.services.verzendsoort import (
    PAST_DOOR_BRIEVENBUS,
    TE_VEEL_VOOR_BRIEVENBUS,
    TE_ZWAAR_VOOR_BRIEVENBUS,
    Verzending,
    VerzendInstellingen,
    VerzendRegel,
    bepaal_verzending,
)

AAN = VerzendInstellingen(brievenbuspakje_aan=True, max_gram=2000)
UIT = VerzendInstellingen(brievenbuspakje_aan=False, max_gram=2000)


def koffie(n: int) -> VerzendRegel:
    return VerzendRegel("Koffie", n, 2, 250)


def zaden(n: int) -> VerzendRegel:
    return VerzendRegel("Zaden", n, 3, 250)


MEEL = VerzendRegel("Meel 1 kg", 1, None, 1000)
BAKPOEDER = VerzendRegel("Bakpoeder", 6, 6, 400)


def _bepaal(
    regels: list[VerzendRegel],
    instellingen: VerzendInstellingen = AAN,
    fulfilment: str = "delivery",
    subtotaal: str = "20",
    drempel: str | None = "75",
) -> Verzending:
    return bepaal_verzending(
        regels,
        instellingen,
        fulfilment_type=fulfilment,
        subtotaal_incl=Decimal(subtotaal),
        drempel_incl=Decimal(drempel) if drempel is not None else None,
    )


class SoortTests(SimpleTestCase):
    def test_tabel(self) -> None:
        rijen = [
            ([koffie(2)], "brievenbuspakje", PAST_DOOR_BRIEVENBUS),
            ([koffie(3)], "pakket", TE_VEEL_VOOR_BRIEVENBUS),
            ([koffie(1), zaden(1)], "brievenbuspakje", PAST_DOOR_BRIEVENBUS),
            ([koffie(1), MEEL], "pakket", "Met Meel 1 kg wordt het een pakket"),
            ([BAKPOEDER], "pakket", TE_ZWAAR_VOOR_BRIEVENBUS),
            ([zaden(1), zaden(1), zaden(1)], "brievenbuspakje", PAST_DOOR_BRIEVENBUS),
            ([VerzendRegel("Thee", 1, 2, None)], "brievenbuspakje", PAST_DOOR_BRIEVENBUS),
            ([VerzendRegel("Pot", 1, 0, 100)], "pakket", "Met Pot wordt het een pakket"),
            ([], "pakket", ""),
            ([VerzendRegel("Koffie", 10_000, 6, 250)], "pakket", TE_VEEL_VOOR_BRIEVENBUS),
        ]
        for regels, soort, reden in rijen:
            with self.subTest(regels=regels):
                uitkomst = _bepaal(regels)
                self.assertEqual((uitkomst.soort, uitkomst.reden), (soort, reden))
                self.assertEqual(uitkomst.past_door_brievenbus, soort == "brievenbuspakje")

    def test_brievenbuspakje_uit(self) -> None:
        uitkomst = _bepaal([koffie(1)], instellingen=UIT)
        self.assertEqual((uitkomst.soort, uitkomst.reden), ("pakket", ""))

    def test_ophalen(self) -> None:
        uitkomst = _bepaal([koffie(5), MEEL], fulfilment="pickup")
        self.assertIsNone(uitkomst.soort)
        self.assertEqual(uitkomst.reden, "")


class GratisTests(SimpleTestCase):
    def test_drempel(self) -> None:
        for subtotaal, drempel, gratis in (
            ("75", "75", True),
            ("80", "75", True),
            ("74.99", "75", False),
            ("500", None, False),
        ):
            with self.subTest(subtotaal=subtotaal, drempel=drempel):
                uitkomst = _bepaal([koffie(2)], subtotaal=subtotaal, drempel=drempel)
                self.assertEqual(uitkomst.gratis, gratis)
                self.assertEqual(uitkomst.soort, "brievenbuspakje")


class FoutTests(SimpleTestCase):
    def test_aantal_nul_of_negatief(self) -> None:
        for aantal in (0, -1):
            with self.subTest(aantal=aantal), self.assertRaises(ValueError):
                _bepaal([koffie(1), VerzendRegel("Koffie", aantal, 2, 250)])

    def test_onbekend_fulfilment(self) -> None:
        for fulfilment in ("counter", ""):
            with self.subTest(fulfilment=fulfilment), self.assertRaises(ValueError):
                _bepaal([koffie(1)], fulfilment=fulfilment)

    def test_instellingen_van_tenant(self) -> None:
        tenant = SimpleNamespace(
            brievenbuspakje_aan=True, brievenbus_max_gram=1500, pakket_max_gram=None
        )
        self.assertEqual(
            VerzendInstellingen.van_tenant(tenant),
            VerzendInstellingen(brievenbuspakje_aan=True, max_gram=1500),
        )
