"""De weergave-keuze op het rekenblad en het voorbeeld (klikproef 9 dec 2026, ×N via de server):
N keer het recept (besluit productowner 9 dec)."""

from __future__ import annotations

import json
from typing import Any

from recipes.tests.harnas.typen import eigen_regels
from recipes.tests.test_services_recept_getypt import _Basis, _w


class WeergaveViewTests(_Basis):
    def _blad(self, query: str = "") -> Any:
        return self.client.get(f"/recipes/api/recipes/{self.recept.pk}/rekenblad/{query}")

    def _voorbeeld(self, body: Any) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{self.recept.pk}/rekenblad/voorbeeld/",
            data=json.dumps(body, default=str),
            content_type="application/json",
        )

    def _gram(self, blad: dict[str, Any], regel_id: int) -> tuple[float, float]:
        """(gram op het rekenblad, getoonde gram in de weergave) van *regel_id*."""
        for sleutel, rs in blad["regels"].items():
            for i, r in enumerate(rs):
                if r["regel_id"] == regel_id:
                    return r["gram"], blad["weergave"]["regels"][sleutel][i]
        raise AssertionError(regel_id)

    def test_rekenblad_met_keuze(self) -> None:
        antwoord = self._blad("?keer=2")
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        blad = antwoord.json()
        self.assertEqual(blad["weergave"]["aantal"], 2)
        gram, getoond = self._gram(blad, self.water[0])
        # Getoond rekent de server exact op 2x; gram is op 0,01 g afgerond, dus 2x gram wijkt tot
        # 0,01 af (sinds 10 dec 2026 geeft het verlies geen eindige factor meer).
        self.assertAlmostEqual(getoond, 2 * gram, delta=0.0101)

    def test_rekenblad_zonder_keuze_zonder_weergave(self) -> None:
        self.assertNotIn("weergave", self._blad().json())

    def test_ongeldige_keuze_weigert(self) -> None:
        for query in ("?keer=0", "?keer=10000", "?keer=abc", "?keer=-1"):
            with self.subTest(query=query):
                self.assertEqual(self._blad(query).status_code, 400)
        for ruw in ([1, 2], "20", {"keer": 0}, {"stuk": 2}):
            with self.subTest(ruw=ruw):
                self.assertEqual(self._voorbeeld({"weergave": ruw}).status_code, 400)

    def test_voorbeeld_getypt_rekent_de_weergave_op_de_stand(self) -> None:
        """De weergave hoort bij wat het voorbeeld toont, niet bij het opgeslagen recept."""
        antwoord = self._voorbeeld(
            {
                "wijzigingen": [_w("regel", self.water[0], "200", "g")],
                "weergave": {"keer": 3},
            }
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        blad = antwoord.json()
        gram, getoond = self._gram(blad, self.water[0])
        self.assertAlmostEqual(gram, 200, delta=0.01)
        self.assertAlmostEqual(getoond, 600, delta=0.005)

    def test_typen_op_n_keer_getypt_is_getoond_na_opslaan(self) -> None:
        """Besluit 9 dec: typen op 10x deelt de server door 10; na opslaan en herladen staat er
        op 10x wat er getypt is."""
        getypt = [_w("regel", self.water[0], "2345", "g", keer=10)]
        antwoord = self._voorbeeld({"wijzigingen": getypt, "weergave": {"keer": 10}})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        gram, getoond = self._gram(antwoord.json(), self.water[0])
        self.assertEqual((gram, getoond), (234.5, 2345.0))
        opgeslagen = self.client.post(
            f"/recipes/api/recipes/{self.recept.pk}/opslaan/",
            data=json.dumps(
                {"wijzigingen": getypt, "loaded_updated_at": self.recept.updated_at.isoformat()}
            ),
            content_type="application/json",
        )
        self.assertEqual(opgeslagen.status_code, 200, opgeslagen.content)
        gram, getoond = self._gram(self._blad("?keer=10").json(), self.water[0])
        self.assertEqual((gram, getoond), (234.5, 2345.0))

    def test_voorbeeld_oude_invoer_geeft_ook_de_weergave(self) -> None:
        antwoord = self._voorbeeld({"weergave": {"keer": 4}})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertEqual(antwoord.json()["weergave"]["aantal"], 4)

    def test_een_andere_bakkerij_ziet_niets(self) -> None:
        antwoord = self.other_client.get(f"/recipes/api/recipes/{self.recept.pk}/rekenblad/?keer=2")
        self.assertIn(antwoord.status_code, (403, 404))


class WaterBlijftBijNTests(_Basis):
    """Klikproef 9 dec (middel), de productowner "1a": op 37x typt de bakker zout 10,9 g in Pain de campagne
    (procenten); water schoof van 9.348,51 naar 9.348,48 g (9,349 -> 9,348 kg) omdat Nx rekent op
    batch_g op 0,01 g maal N. Water raakte hij niet aan: dat blijft gelijk."""

    def setUp(self) -> None:
        super().setUp()
        from decimal import Decimal

        from recipes.models import Recipe
        from recipes.services.calc.batch_vullen import vul_batch_g
        from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
        from recipes.tests.harnas.vormen import regels

        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Pain de campagne",
            input_mode="pct",
            final_weight=Decimal("700"),
            default_quantity=1,
            production_loss=Decimal("10"),
            bake_loss=Decimal("5"),
        )
        regels(
            self.recept,
            self.tenant,
            [
                ("Tarwebloem", "80", None),
                ("Roggemeel", "20", None),
                ("Water", "60", None),
                ("Zout", "2", None),
            ],
        )
        leg_rekenwijze_vast(self.recept)
        vul_batch_g(self.recept)
        self.recept.refresh_from_db()
        blad = self._blad().json()
        self.regel = {r["naam"]: r["regel_id"] for r in eigen_regels(blad, self.recept)}

    def _blad(self, query: str = "") -> Any:
        return self.client.get(f"/recipes/api/recipes/{self.recept.pk}/rekenblad/{query}")

    def _getoond(self, blad: dict[str, Any], regel_id: int) -> float:
        for sleutel, rs in blad["regels"].items():
            for i, r in enumerate(rs):
                if r["regel_id"] == regel_id:
                    return float(blad["weergave"]["regels"][sleutel][i])
        raise AssertionError(regel_id)

    def test_zout_typen_op_37x_laat_water_staan(self) -> None:
        voor = self._getoond(self._blad("?keer=37").json(), self.regel["Water"])
        for zout in ("10.9", "11.5", "7.3"):
            with self.subTest(zout=zout):
                antwoord = self.client.post(
                    f"/recipes/api/recipes/{self.recept.pk}/rekenblad/voorbeeld/",
                    data=json.dumps(
                        {
                            "wijzigingen": [_w("regel", self.regel["Zout"], zout, "g", keer=37)],
                            "weergave": {"keer": 37},
                        }
                    ),
                    content_type="application/json",
                )
                self.assertEqual(antwoord.status_code, 200, antwoord.content)
                blad = antwoord.json()
                self.assertEqual(self._getoond(blad, self.regel["Zout"]), float(zout))
                self.assertEqual(self._getoond(blad, self.regel["Water"]), voor)
