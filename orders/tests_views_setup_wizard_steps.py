"""Boekhoudwizard stap 6 en 7: omzet en btw, en geld (PLAN_BOEKHOUDWIZARD, COMMIT_7b1)."""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup
from orders.tests_services_setup_wizard_snelstart import _credentials
from orders.tests_snelstart_list_setup import KAS, MEMO, OMZET_HOOG, OMZET_LAAG, ONLINE, PIN

_URL = reverse("orders:setup_wizard")


class RevenueAndMoneyStepTests(MadeFlowTestCase):
    """Met een gekoppelde SnelStart (lijsten uit de testcache) en stap 1 tot en met 5 af."""

    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials=_credentials(),
            books_from=date(2026, 11, 1),
        )
        AccountingSetupDraft.objects.create(
            tenant=self.tenant,
            package="snelstart",
            answers={"revenue_journal": KAS, "receipts_journal": MEMO},
        )

    def _answers(self) -> dict[str, str]:
        return dict(AccountingSetupDraft.objects.get(tenant=self.tenant).answers)

    def test_omzet_per_tarief_met_voorstel(self) -> None:
        resp = self.client.get(f"{_URL}?step=6")
        self.assertContains(resp, "Op welke omzetrekening boekt MadeFlow?")
        self.assertContains(resp, "voorstel")

    def test_omzet_bewaren_en_door_naar_geld(self) -> None:
        resp = self.client.post(
            f"{_URL}?step=6", {"revenue_0900": OMZET_LAAG, "revenue_2100": OMZET_HOOG}
        )
        self.assertRedirects(resp, f"{_URL}?step=7", fetch_redirect_response=False)
        self.assertEqual(self._answers()["revenue_0900"], OMZET_LAAG)
        page = self.client.get(f"{_URL}?step=7")
        self.assertContains(page, "Waar komt het geld binnen?")
        self.assertContains(page, "eigen tussenrekening")

    def test_geld_bewaren(self) -> None:
        self.client.post(f"{_URL}?step=6", {"revenue_0900": OMZET_LAAG, "revenue_2100": OMZET_HOOG})
        self.client.post(f"{_URL}?step=7", {"pay_pin": PIN, "pay_mollie": ONLINE})
        self.assertEqual(self._answers()["pay_pin"], PIN)

    def test_geld_niet_voor_omzet_af_is(self) -> None:
        resp = self.client.post(f"{_URL}?step=7", {"pay_pin": PIN, "pay_mollie": ONLINE})
        self.assertRedirects(resp, f"{_URL}?step=6", fetch_redirect_response=False)
        self.assertNotIn("pay_pin", self._answers())

    def test_geen_memoriaal_uitleg_bij_een_kasdagboek(self) -> None:
        self.assertNotContains(self.client.get(f"{_URL}?step=5"), "memoriaalboeking per dag")


class ExactJournalIntroTests(MadeFlowTestCase):
    """Remco (1 dec): elke boekhouder verwacht kasomzet in het kasboek; de stap zegt waarom niet."""

    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2026, 11, 1),
        )
        attach_token_chain(config)
        with_setup(config)

    def test_dagboekstap_legt_het_kasboek_uit(self) -> None:
        resp = self.client.get(f"{_URL}?step=5")
        self.assertContains(resp, "één kasboeking in je kasboek")
        self.assertContains(resp, "Exact kiest de boekstuknummers")
        self.assertNotContains(resp, "memoriaal")


_MONEY = reverse("orders:setup_wizard_money")


class MoneySwitchViewTests(MadeFlowTestCase):
    """W8: fooi en bitcoin aanzetten vanuit de geldstap (Exact, stap 7)."""

    def setUp(self) -> None:
        from kassa.models import KassaTrustedDevice

        super().setUp()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2026, 11, 1),
        )
        attach_token_chain(config)
        with_setup(config)
        KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="b" * 64, label="Toonbank"
        )

    def test_fooi_aan_en_dan_vraagt_de_stap_de_rekening(self) -> None:
        self.assertNotContains(self.client.get(f"{_URL}?step=7"), 'name="tip_account"')
        resp = self.client.post(_MONEY, {"switch": "tip_on", "confirm": "on"})
        self.assertRedirects(resp, f"{_URL}?step=7", fetch_redirect_response=False)
        page = self.client.get(f"{_URL}?step=7")
        self.assertContains(page, 'name="tip_account"')
        self.assertContains(page, "Fooi uitzetten")

    def test_uitzetten_zonder_vinkje_doet_niets(self) -> None:
        self.client.post(_MONEY, {"switch": "tip_on", "confirm": "on"})
        resp = self.client.post(_MONEY, {"switch": "tip_off"})
        self.assertContains(resp, "Vink aan dat je het echt wilt uitzetten.")
        self.assertContains(self.client.get(f"{_URL}?step=7"), 'name="tip_account"')

    def test_bitcoin_aan_zonder_wallet_wijst_naar_koppelen(self) -> None:
        self.client.post(_MONEY, {"switch": "bitcoin_on", "confirm": "on"})
        self.tenant.refresh_from_db()
        self.assertTrue(self.tenant.bitcoin_enabled)
        page = self.client.get(f"{_URL}?step=7")
        self.assertContains(page, "Koppel je wallet")
        self.assertContains(page, 'name="pay_bitcoin"')

    def test_alleen_de_eigenaar(self) -> None:
        from core.models import TenantStaff

        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.post(_MONEY, {"switch": "bitcoin_on"}).status_code, 403)
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.bitcoin_enabled)

    def test_lopende_koppeling_vraagt_een_vinkje_bij_aanzetten(self) -> None:
        page = self.client.get(f"{_URL}?step=7")
        self.assertContains(page, "Je boekhouding loopt al.")
        resp = self.client.post(_MONEY, {"switch": "bitcoin_on"})
        self.assertContains(resp, "Vink aan dat je het nu wilt aanzetten.")
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.bitcoin_enabled)


class MoneybirdTipTests(MadeFlowTestCase):
    """Moneybird kent geen fooirekening: geen schakelaar en de POST wordt geweigerd."""

    def test_geen_fooi_bij_moneybird(self) -> None:
        from kassa.models import KassaTrustedDevice
        from orders.models import FreeLinePreset

        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="moneybird", answers={})
        KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="c" * 64, label="Toonbank"
        )
        number = None
        for n in range(1, 9):
            resp = self.client.get(f"{_URL}?step={n}")
            if "Waar komt het geld binnen?" in resp.content.decode():
                number = n
                break
        self.assertIsNotNone(number)
        self.assertContains(resp, "Fooi kan bij dit pakket nog niet via MadeFlow.")
        self.assertNotContains(resp, "Ja, fooi aanzetten")
        resp = self.client.post(_MONEY, {"switch": "tip_on", "confirm": "on"})
        self.assertFalse(FreeLinePreset.objects.filter(tenant=self.tenant).exists())
