"""Het kassascherm met en zonder cadeaubonnen (render-tests bij PLAN_KASSA_CADEAUBON)."""

from __future__ import annotations

from unittest.mock import patch

from kassa.tests_pin_ccv import CcvKassaFixture


class CadeaubonSchermTests(CcvKassaFixture):
    def html(self) -> str:
        response = self.client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def _aan(self) -> None:
        self.tenant.gift_vouchers_enabled = True
        self.tenant.save(update_fields=["gift_vouchers_enabled"])

    def test_zonder_cadeaubonnen_blijft_het_scherm_zoals_het_was(self) -> None:
        html = self.html()
        self.assertNotIn("openCadeaubon()", html)
        self.assertNotIn("k-cadeaubon-titel", html)
        self.assertIn("@click=\"finalizeSale('contant')\"", html)

    def test_met_cadeaubonnen_staat_de_tegel_bij_toonbank_tafel_en_splitsen(self) -> None:
        self._aan()
        html = self.html()
        # Toonbank en tafelrekening elk één tegel, plus het venster zelf.
        self.assertGreaterEqual(html.count('@click="openCadeaubon()"'), 2)
        self.assertIn("@click=\"splitsBetaal('cadeaubon')\"", html)
        self.assertIn('id="k-cadeaubon-titel"', html)
        self.assertIn("Scan de QR op de bon of tik de code in.", html)
        self.assertIn("js/kassa/cadeaubon.js", html)

    def test_zonder_bitcoin_staan_de_tegels_twee_bij_twee(self) -> None:
        self._aan()
        html = self.html()
        self.assertNotIn("startBitcoinSale()", html)
        toonbank = html[html.index("@click=\"finalizeSale('contant')\"") :]
        volgorde = [
            toonbank.index(k) for k in ("startQrSale()", "openCadeaubon()", "openSplitsen()")
        ]
        self.assertEqual(volgorde, sorted(volgorde))

    def test_met_bitcoin_contant_en_splitsen_boven_bitcoin_cadeaubon_en_qr(self) -> None:
        self._aan()
        with patch("pricing.services.bitcoin_configured", return_value=True):
            html = self.html()
        toonbank = html[html.index("@click=\"finalizeSale('contant')\"") :]
        volgorde = [
            toonbank.index(k)
            for k in ("openSplitsen()", "startBitcoinSale()", "openCadeaubon()", "startQrSale()")
        ]
        self.assertEqual(volgorde, sorted(volgorde))

    def test_de_groene_strook_kent_het_bondeel(self) -> None:
        self.assertIn("Betaald, cadeaubon", self.html())

    def test_afhalen_heeft_de_tegel_in_de_betaalstap_en_in_splitsen(self) -> None:
        """COMMIT_11: Afhalen betaalt met de bon op de afhaalbestelling (afhaal_cadeaubon.js)."""
        self._aan()
        html = self.html()
        # Het venster Splitsen van toonbank/tafel en dat van Afhalen.
        self.assertEqual(html.count("splitsBetaal('cadeaubon')"), 2)
        afhalen = html[html.index("@click=\"settleAndPickup(openOrder, 'contant')\"") :]
        volgorde = [
            afhalen.index(k) for k in ("startQr(openOrder)", "openCadeaubon()", "openSplitsen()")
        ]
        self.assertEqual(volgorde, sorted(volgorde))
        self.assertIn("js/kassa/afhaal_cadeaubon.js", html)
        # Het merkteken voor cadeaubon.js staat er één keer, ook met twee vensters.
        self.assertEqual(html.count('id="k-cadeaubon-aan"'), 1)

    def test_zonder_cadeaubonnen_blijft_afhalen_zoals_het_was(self) -> None:
        html = self.html()
        self.assertEqual(html.count("splitsBetaal('cadeaubon')"), 0)
        self.assertIn("@click=\"settleAndPickup(openOrder, 'contant')\"", html)

    def test_geschiedenis_heeft_een_tweede_ingang_naar_de_code_en_het_retourvenster_de_bonregel(
        self,
    ) -> None:
        self._aan()
        html = self.html()
        self.assertIn('@click.stop="bonToonVerkocht(order.id, true)"', html)
        self.assertIn("retourContant(retourOrder)", html)
        self.assertIn("retourOpBon(retourOrder)", html)
        self.assertIn('id="kassa-cadeaubon-regels"', html)

    def test_zonder_cadeaubonnen_geen_ingang_in_geschiedenis(self) -> None:
        self.assertNotIn("bonToonVerkocht(order.id, true)", self.html())
