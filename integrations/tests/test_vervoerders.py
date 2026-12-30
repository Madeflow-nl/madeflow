"""Vervoerder-adapter: Protocol, NepAdapter, registry en statusrang (COMMIT_16a)."""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from integrations.vervoerders.base import (
    AANGEVRAAGD,
    BEZORGD,
    FOUT,
    LABEL_GEMAAKT,
    ONDERWEG,
    RetourAanvraag,
    Vervoerder,
    VervoerderFout,
    ZendingAanvraag,
    status_rang,
)
from integrations.vervoerders.nep import NepAdapter
from integrations.vervoerders.registry import adapter_voor

AANVRAAG = ZendingAanvraag(
    referentie="KRS-1042",
    soort="pakket",
    naam="Anne",
    straat="Dorpsstraat",
    huisnummer="12",
    toevoeging="a",
    postcode="1234AB",
    plaats="Ergens",
)


class NepAdapterTests(SimpleTestCase):
    def test_voldoet_aan_protocol(self) -> None:
        self.assertIsInstance(NepAdapter(), Vervoerder)

    def test_maak_zending_idempotent(self) -> None:
        adapter = NepAdapter()
        eerste = adapter.maak_zending(AANVRAAG)
        self.assertEqual(adapter.maak_zending(AANVRAAG), eerste)
        self.assertEqual(eerste.extern_id, "NEP-KRS-1042")
        self.assertTrue(eerste.barcode.startswith("3SNEP"))

    def test_label_is_een_pdf_op_a6(self) -> None:
        pdf = NepAdapter().haal_label("NEP-KRS-1042")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertEqual(pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page "), 1)
        self.assertIn(b"297.6378", pdf)  # A6-hoogte in punten (148 mm)

    def test_retour_en_status(self) -> None:
        adapter = NepAdapter()
        retour = adapter.maak_retour(RetourAanvraag("NEP-KRS-1042", "Anne", "a@x.nl"))
        self.assertEqual(retour.extern_id, "NEP-RETOUR-NEP-KRS-1042")
        vertaling = adapter.vertaal_status({"status": 3, "barcode": "3SNEPX"}, "1234AB")
        assert vertaling is not None
        self.assertEqual(vertaling.status, ONDERWEG)
        self.assertIsNone(adapter.vertaal_status({"status": 99}, "1234AB"))


class RegistryTests(SimpleTestCase):
    def test_nep_als_toegestaan(self) -> None:
        koppeling = SimpleNamespace(provider="nep", is_active=True)
        self.assertIsInstance(adapter_voor(koppeling), NepAdapter)

    @override_settings(VERVOERDER_NEP_TOEGESTAAN=False)
    def test_nep_uit_faalt(self) -> None:
        with self.assertRaises(VervoerderFout):
            adapter_voor(SimpleNamespace(provider="nep", is_active=True))

    def test_onbekend_of_inactief_faalt(self) -> None:
        for koppeling in (
            SimpleNamespace(provider="onbekend", is_active=True),
            SimpleNamespace(provider="nep", is_active=False),
        ):
            with self.subTest(koppeling=koppeling), self.assertRaises(VervoerderFout):
                adapter_voor(koppeling)


class StatusRangTests(SimpleTestCase):
    def test_strikt_oplopend(self) -> None:
        rangen = [status_rang(s) for s in (AANGEVRAAGD, LABEL_GEMAAKT, ONDERWEG, BEZORGD)]
        self.assertEqual(rangen, sorted(set(rangen)))
        self.assertLess(status_rang(FOUT), status_rang(AANGEVRAAGD))
        with self.assertRaises(ValueError):
            status_rang("kwijt")


class MyParcelStatusTabelTests(SimpleTestCase):
    """Tabel tegen developer.myparcel.nl (data types, shipment status)."""

    def test_codes(self) -> None:
        from integrations.vervoerders.myparcel_status import vertaal_myparcel_status

        verwacht = {2: "label_gemaakt", 3: "onderweg", 7: "bezorgd", 19: "bezorgd", 36: "bezorgd"}
        for code, status in verwacht.items():
            with self.subTest(code=code):
                self.assertEqual(vertaal_myparcel_status(code), status)
        for code in (1, 10, 11, 13, 16, 17, 30):
            with self.subTest(code=code):
                self.assertIsNone(vertaal_myparcel_status(code))
