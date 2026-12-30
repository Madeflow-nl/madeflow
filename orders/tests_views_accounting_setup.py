"""De inrichtkaart: wat de eigenaar ziet en wat opslaan doet."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.urls import reverse

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_setup_card import setup_card
from orders.services.providers import exact_setup
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup


class InrichtkaartBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION, "division_name": "IJssalon Voorbeeld"},
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        self.tab = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})

    def _wis_inrichting(self) -> None:
        self.config.credentials.pop(exact_setup.SETUP_KEY, None)
        self.config.books_from = None
        self.config.save(update_fields=["credentials", "books_from"])


class KaartTests(InrichtkaartBase):
    def test_volledig_toont_dat_madeflow_boekt_en_in_welke_administratie(self) -> None:
        resp = self.client.get(self.tab)
        self.assertContains(resp, "MadeFlow boekt elke nacht de dagomzet en je facturen in Exact")
        self.assertContains(resp, "IJssalon Voorbeeld (nr. 100200)")

    def test_onvolledig_toont_dat_er_niets_geboekt_wordt_en_hoeveel_ontbreekt(self) -> None:
        self._wis_inrichting()
        resp = self.client.get(self.tab)
        self.assertContains(resp, "MadeFlow boekt nog niets in Exact Online.")
        self.assertContains(resp, "er gaat niets verloren")
        card = setup_card(self.config)
        assert card is not None
        self.assertFalse(card["complete"])
        self.assertEqual(card["missing"][0], "Kies vanaf welke datum MadeFlow boekt.")

    def test_keuzelijsten_tonen_alleen_wat_gekozen_mag_worden(self) -> None:
        card = setup_card(self.config)
        assert card is not None
        self.assertEqual([j["code"] for j in card["revenue_journals"]], ["10"])
        negen = card["vat_rows"][0]
        self.assertEqual([c["code"] for c in negen["codes"]], ["3"])
        nul = card["vat_rows"][2]
        self.assertEqual([c["code"] for c in nul["codes"]], ["20"])
        self.assertNotIn("1000", [a["code"] for a in card["payment_accounts"]])
        # Eén kasboek (7 dec 2026): contant staat op de kasrekening van het kasboek, geen eigen rij.
        self.assertEqual([r["role"] for r in card["payment_rows"]], ["pin", "mollie"])

    def test_oude_rekeningkoppeling_staat_niet_naast_de_inrichtkaart(self) -> None:
        resp = self.client.get(self.tab)
        self.assertNotContains(resp, "Grootboek-koppeling per rubriek")
        self.assertNotContains(resp, "Vaste systeemrekeningen")

    def test_kaart_toont_de_stand_en_de_knop_naar_de_wizard_geen_formulier(self) -> None:
        """10c2 (2 dec 2026): inrichten gaat via de wizard; de stand en het verversen blijven."""
        resp = self.client.get(self.tab)
        self.assertContains(resp, f'href="{reverse("orders:setup_wizard")}"')
        self.assertContains(resp, "Inrichting bekijken of wijzigen")
        self.assertContains(resp, reverse("orders:accounting_setup_refresh"))
        self.assertNotContains(resp, 'name="revenue_journal"')
        self.assertNotContains(resp, "laten aanmaken")

    def test_moneybird_heeft_geen_inrichtkaart(self) -> None:
        self.config.provider = "moneybird"
        self.assertIsNone(setup_card(self.config))


class StandTests(InrichtkaartBase):
    def test_verlopen_koppeling_is_zichtbaar_met_opnieuw_koppelen(self) -> None:
        self.config.last_error = (
            "Koppeling met Exact Online verlopen - koppel opnieuw via Instellingen"
        )
        self.config.save(update_fields=["last_error"])
        resp = self.client.get(self.tab)
        self.assertContains(resp, "Koppeling met Exact Online verlopen")
        self.assertContains(resp, "Opnieuw koppelen")
        self.assertContains(resp, "/orders/oauth/start/exact/")
        self.assertNotContains(resp, "MadeFlow boekt elke nacht")

    @patch("orders.services.providers.exact_setup.client.get_rows", return_value=[])
    def test_verversen_met_lege_respons_meldt_het_en_laat_de_lijsten_staan(
        self, rows: MagicMock
    ) -> None:
        resp = self.client.post(reverse("orders:accounting_setup_refresh"), follow=True)
        self.assertIn("Verversen mislukt", " ".join(str(m) for m in resp.context["messages"]))
        self.config.refresh_from_db()
        self.assertTrue(self.config.credentials[exact_setup.ACCOUNTS_KEY])
