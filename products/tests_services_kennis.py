"""Tests voor productkennis: kenmerken, sjablonen en T-typen (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from products.kennis_sjablonen import T_TYPEN, sjabloon_voor, soort_van, t_typen_tabel
from products.models import Kenmerk, Product, ProductCategory
from products.services.kennis import (
    kenmerken_voor,
    lege_sjabloonrijen,
    schoon_kenmerken,
    vragen_voor,
    zet_kenmerken,
    zet_vragen,
)


class SjabloonTests(TwoTenantTestCase):
    def test_soort_uit_categorienaam(self) -> None:
        self.assertEqual(soort_van(["Meel & bloem"]), "meel")
        self.assertEqual(soort_van(["Koffie"]), "koffie")
        self.assertEqual(soort_van(["Zaden, noten & ontbijt"]), "zaden_noten")
        self.assertEqual(soort_van(["Gereedschap"]), "gereedschap")
        self.assertIsNone(soort_van(["Brood"]))
        self.assertIsNone(soort_van([]))

    def test_sjabloon_en_t_typen_alleen_bij_meel(self) -> None:
        self.assertEqual(sjabloon_voor(["Meel & bloem"])[0], "Type")
        self.assertEqual(sjabloon_voor(["Brood"]), ())
        self.assertEqual(t_typen_tabel("meel"), T_TYPEN)
        self.assertEqual(t_typen_tabel("koffie"), ())
        self.assertIn("T55", [r["frans"] for r in T_TYPEN])


class KenmerkenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = ProductCategory.objects.create(
            tenant=self.tenant, name="Meel & bloem", slug="meel"
        )
        self.lennox = Product.objects.create(tenant=self.tenant, name="Lennox")
        self.lennox.categories.add(self.meel)

    def test_zetten_en_lezen_in_volgorde(self) -> None:
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Molen", "waarde": "Joeswert"}],
        )
        self.assertEqual(
            kenmerken_voor(self.lennox),
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Molen", "waarde": "Joeswert"}],
        )

    def test_vervangen_en_lege_waarden_vallen_weg(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Ras", "waarde": "Lennox"}, {"sleutel": "Maling", "waarde": " "}],
        )
        self.assertEqual(kenmerken_voor(self.lennox), [{"sleutel": "Ras", "waarde": "Lennox"}])

    def test_dubbele_sleutel_geweigerd_zonder_iets_te_wissen(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        with self.assertRaises(ValidationError):
            zet_kenmerken(
                self.lennox,
                [{"sleutel": "Type", "waarde": "a"}, {"sleutel": "type", "waarde": "b"}],
            )
        self.assertEqual(kenmerken_voor(self.lennox), [{"sleutel": "Type", "waarde": "T55"}])

    def test_schoon_kenmerken_normaliseert_zonder_database(self) -> None:
        rijen = [{"sleutel": " Type ", "waarde": " T55 "}, {"sleutel": "Ras", "waarde": ""}]
        self.assertEqual(schoon_kenmerken(rijen), [("Type", "T55")])
        with self.assertRaises(ValidationError):
            schoon_kenmerken([{"sleutel": "a", "waarde": "1"}, {"sleutel": "A", "waarde": "2"}])

    def test_te_veel_kenmerken_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            zet_kenmerken(self.lennox, [{"sleutel": f"k{i}", "waarde": "x"} for i in range(31)])

    def test_database_weigert_dubbele_sleutel(self) -> None:
        Kenmerk.objects.create(product=self.lennox, sleutel="Type", waarde="T55")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Kenmerk.objects.create(product=self.lennox, sleutel="Type", waarde="T65")

    def test_lege_sjabloonrijen_slaan_bestaande_over(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        sleutels = [r["sleutel"] for r in lege_sjabloonrijen(self.lennox)]
        self.assertNotIn("Type", sleutels)
        self.assertIn("Molen", sleutels)
        self.assertEqual(lege_sjabloonrijen(Product(tenant=self.tenant, name="Nieuw")), [])

    def test_gebruik_en_waarom_de_bakker_zijn_tekstvelden(self) -> None:
        self.lennox.gebruik = "Voor wit brood."
        self.lennox.waarom_de_bakker = "Mijn broodbloem."
        self.lennox.save()
        self.lennox.refresh_from_db()
        self.assertEqual(self.lennox.gebruik, "Voor wit brood.")


class VragenTests(TwoTenantTestCase):
    def test_zetten_lezen_en_lege_regels(self) -> None:
        p = Product.objects.create(tenant=self.tenant, name="Lennox")
        zet_vragen(
            p,
            [
                {
                    "vraag": "Hoe bewaar ik het?",
                    "antwoord": "Droog en koel, in een afgesloten bak.",
                },
                {"vraag": "Zonder antwoord", "antwoord": ""},
            ],
        )
        self.assertEqual(
            vragen_voor(p),
            [{"vraag": "Hoe bewaar ik het?", "antwoord": "Droog en koel, in een afgesloten bak."}],
        )

    def test_te_veel_vragen_geweigerd(self) -> None:
        p = Product.objects.create(tenant=self.tenant, name="Lennox")
        with self.assertRaises(ValidationError):
            zet_vragen(p, [{"vraag": f"v{i}", "antwoord": "a"} for i in range(16)])
