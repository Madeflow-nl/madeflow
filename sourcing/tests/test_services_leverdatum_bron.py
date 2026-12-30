"""Leverdatum per leverancier: de datum op de bon, of de factuurdatum (besluit productowner 23 nov 2026)."""

from __future__ import annotations

from datetime import date

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from sourcing.models import LeverdatumBron, Levering, Supplier
from sourcing.services.levering_intake import (
    apply_extractie_to_levering,
    besteldatum_hint,
    leverdatum_van_bon,
)
from sourcing.services.pakbon_extract import PakbonExtractie, PakbonRegel, _to_extractie

BESTELD = "2026-04-16"
GEFACTUREERD = "2026-04-19"


class LeverdatumBronTests(FrozenTimeMixin, MadeFlowTestCase):
    def _bon(self, factuurdatum: str | None = GEFACTUREERD) -> PakbonExtractie:
        return PakbonExtractie(
            leverancier="Testmolen",
            leveringsdatum=BESTELD,
            leesbaar=True,
            regels=[PakbonRegel("Tarwebloem", 25.0, "kg", True, True)],
            factuurdatum=factuurdatum,
        )

    def _levering(self, bron: str) -> Levering:
        supplier = Supplier.objects.create(
            tenant=self.tenant, name="Testmolen", leverdatum_bron=bron
        )
        return Levering.objects.create(tenant=self.tenant, supplier=supplier)

    def test_leverancier_op_factuurdatum_krijgt_de_factuurdatum(self) -> None:
        levering = self._levering(LeverdatumBron.FACTUURDATUM)

        apply_extractie_to_levering(levering, self._bon())

        levering.refresh_from_db()
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 19))

    def test_zonder_factuurdatum_blijft_de_bondatum(self) -> None:
        levering = self._levering(LeverdatumBron.FACTUURDATUM)

        self.assertEqual(leverdatum_van_bon(levering, self._bon(None)), date(2026, 4, 16))

    def test_factuurdatum_in_de_toekomst_telt_niet(self) -> None:
        levering = self._levering(LeverdatumBron.FACTUURDATUM)

        self.assertEqual(leverdatum_van_bon(levering, self._bon("2027-01-01")), date(2026, 4, 16))

    def test_leverancier_op_bon_negeert_de_factuurdatum(self) -> None:
        levering = self._levering(LeverdatumBron.BON)

        self.assertEqual(leverdatum_van_bon(levering, self._bon()), date(2026, 4, 16))

    def test_nieuwe_leverancier_staat_op_bon(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._bon())

        levering.refresh_from_db()
        assert levering.supplier is not None
        self.assertEqual(levering.supplier.leverdatum_bron, LeverdatumBron.BON)
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 16))

    def test_instelling_van_een_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-leverdatum")
        Supplier.objects.create(
            tenant=ander, name="Testmolen", leverdatum_bron=LeverdatumBron.FACTUURDATUM
        )
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._bon())

        levering.refresh_from_db()
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 16))


class FactuurdatumLezenTests(MadeFlowTestCase):
    def test_factuurdatum_komt_mee_uit_de_lezing(self) -> None:
        raw = {"leverancier": "X", "leveringsdatum": BESTELD, "leesbaar": True, "regels": []}

        self.assertIsNone(_to_extractie(raw).factuurdatum)
        self.assertEqual(
            _to_extractie({**raw, "factuurdatum": GEFACTUREERD}).factuurdatum, GEFACTUREERD
        )
        self.assertEqual(
            _to_extractie({**raw, "leesbaar": False, "factuurdatum": GEFACTUREERD}).factuurdatum,
            GEFACTUREERD,
        )


class BesteldatumHintTests(FrozenTimeMixin, MadeFlowTestCase):
    """De lezing ziet een besteldatum: alleen een melding, de instelling beslist."""

    def _levering(
        self, lezing: dict[str, object] | None, bron: str = LeverdatumBron.BON
    ) -> Levering:
        supplier, _ = Supplier.objects.update_or_create(
            tenant=self.tenant, name="Testmolen", defaults={"leverdatum_bron": bron}
        )
        return Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            leveringsdatum=date(2026, 4, 16),
            ai_respons=lezing,
        )

    def test_vlag_aan_bij_leverancier_op_bon_geeft_de_factuurdatum(self) -> None:
        levering = self._levering({"datum_is_besteldatum": True, "factuurdatum": GEFACTUREERD})

        self.assertEqual(besteldatum_hint(levering), date(2026, 4, 19))

    def test_melding_blijft_na_omzetten_tot_de_bon_opnieuw_gelezen_is(self) -> None:
        """Koude blik 23 nov 2026: omzetten alleen laat de datum fout; de melding blijft staan."""
        levering = self._levering(
            {"datum_is_besteldatum": True, "factuurdatum": GEFACTUREERD},
            LeverdatumBron.FACTUURDATUM,
        )

        self.assertEqual(besteldatum_hint(levering), date(2026, 4, 19))

    def test_leverancier_op_factuurdatum_met_de_juiste_datum_geeft_niets(self) -> None:
        levering = self._levering({"factuurdatum": GEFACTUREERD}, LeverdatumBron.FACTUURDATUM)
        Levering.objects.filter(pk=levering.pk).update(leveringsdatum=date(2026, 4, 19))
        levering.refresh_from_db()

        self.assertIsNone(besteldatum_hint(levering))

    def test_zonder_vlag_bij_leverancier_op_bon_geeft_niets(self) -> None:
        self.assertIsNone(besteldatum_hint(self._levering({"factuurdatum": GEFACTUREERD})))

    def test_opnieuw_lezen_na_omzetten_zet_de_factuurdatum(self) -> None:
        levering = self._levering(
            {"datum_is_besteldatum": True, "factuurdatum": GEFACTUREERD},
            LeverdatumBron.FACTUURDATUM,
        )
        bon = PakbonExtractie(
            leverancier="Testmolen",
            leveringsdatum=BESTELD,
            leesbaar=True,
            regels=[PakbonRegel("Tarwebloem", 25.0, "kg", True, True)],
            factuurdatum=GEFACTUREERD,
            ruw={"datum_is_besteldatum": True, "factuurdatum": GEFACTUREERD},
        )

        apply_extractie_to_levering(levering, bon)
        levering.refresh_from_db()

        self.assertEqual(levering.leveringsdatum, date(2026, 4, 19))
        self.assertIsNone(besteldatum_hint(levering))

    def test_lezing_van_voor_prompt_v3_geeft_niets(self) -> None:
        self.assertIsNone(besteldatum_hint(self._levering({"leveringsdatum": BESTELD})))
        self.assertIsNone(besteldatum_hint(self._levering(None)))

    def test_ongeldige_of_gelijke_factuurdatum_geeft_niets(self) -> None:
        self.assertIsNone(
            besteldatum_hint(self._levering({"datum_is_besteldatum": True, "factuurdatum": "x"}))
        )
        self.assertIsNone(
            besteldatum_hint(
                self._levering({"datum_is_besteldatum": True, "factuurdatum": BESTELD})
            )
        )

    def test_controlescherm_geeft_de_melding_mee(self) -> None:
        from sourcing.views_review import _levering_dict

        levering = self._levering({"datum_is_besteldatum": True, "factuurdatum": GEFACTUREERD})

        self.assertEqual(_levering_dict(levering)["besteldatum_hint"], GEFACTUREERD)


class PromptV3Tests(MadeFlowTestCase):
    def test_schema_vraagt_factuurdatum_en_vlag_en_blijft_strikt(self) -> None:
        from sourcing.services.pakbon_prompt import PAKBON_PROMPT, PAKBON_SCHEMA

        for veld in ("factuurdatum", "datum_is_besteldatum"):
            self.assertIn(veld, PAKBON_SCHEMA["required"])
            self.assertIn(veld, PAKBON_PROMPT)
        self.assertEqual(set(PAKBON_SCHEMA["required"]), set(PAKBON_SCHEMA["properties"]))
