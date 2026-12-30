"""Tests voor oogstanalyses (docs/features/winkelpaginas.md, "Analyses")."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_analyse import Analyse
from sourcing.services.analyse import analyses_voor, zet_analyse

WAARDEN = [
    {"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"},
    {"sleutel": "Valgetal", "waarde": "279", "eenheid": "s"},
    {"sleutel": "Leeg", "waarde": " "},
]


class AnalyseTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.lennox = Product.objects.create(tenant=self.tenant, name="Lennox")

    def test_vastleggen_en_lezen(self) -> None:
        zet_analyse(
            supplier=self.landgoud,
            product=self.lennox,
            oogstjaar=2026,
            partij="Tarwe B2",
            lab="SPNA",
            rapportdatum=date(2026, 9, 4),
            waarden=WAARDEN,
        )
        [analyse] = analyses_voor(self.lennox)
        self.assertEqual(analyse["leverancier"], "Landgoud")
        self.assertEqual(analyse["partij"], "Tarwe B2")
        self.assertEqual(
            analyse["waarden"],
            [
                {"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"},
                {"sleutel": "Valgetal", "waarde": "279", "eenheid": "s"},
            ],
        )

    def test_nieuwste_eerst(self) -> None:
        for jaar, dag in ((2025, date(2025, 9, 1)), (2026, date(2026, 9, 4))):
            zet_analyse(
                supplier=self.landgoud,
                product=self.lennox,
                oogstjaar=jaar,
                rapportdatum=dag,
                waarden=WAARDEN,
            )
        self.assertEqual([a["oogstjaar"] for a in analyses_voor(self.lennox)], [2026, 2025])

    def test_zonder_waarden_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            zet_analyse(
                supplier=self.landgoud, oogstjaar=2026, rapportdatum=date(2026, 9, 4), waarden=[]
            )
        self.assertFalse(Analyse.objects.exists())

    def test_product_van_andere_tenant_geweigerd(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        with self.assertRaises(ValidationError):
            zet_analyse(
                supplier=self.landgoud,
                product=vreemd,
                oogstjaar=2026,
                rapportdatum=date(2026, 9, 4),
                waarden=WAARDEN,
            )
        self.assertFalse(Analyse.objects.exists())

    def test_product_zonder_analyse_geeft_lege_lijst(self) -> None:
        self.assertEqual(analyses_voor(self.lennox), [])

    def test_analyse_van_andere_tenant_lekt_niet(self) -> None:
        ander = Supplier.objects.create(tenant=self.other_tenant, name="Ander")
        Analyse.objects.create(
            tenant=self.other_tenant,
            supplier=ander,
            product=self.lennox,
            oogstjaar=2026,
            rapportdatum=date(2026, 9, 4),
        )
        self.assertEqual(analyses_voor(self.lennox), [])
