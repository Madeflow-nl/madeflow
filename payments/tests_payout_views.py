"""Tests voor het Uitbetalingen-scherm (COMMIT_8): toegang, states, paginering.

Tijd bevroren (wo 2026-05-06) zodat de cumulatief-teller (lopend kalenderjaar)
deterministisch is.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from core.services.encrypted_credentials import set_secret
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from payments.models import MolliePayout, TenantPaymentSettings

_URL = "/orders/rapportage/uitbetalingen/"
_KOP = "Uitbetalingen zijn nog niet gekoppeld"
_UITLEG = "Voor uitbetalingen is de koppeling via inloggen bij Mollie nodig."
_SLEUTEL_ZIN = "Betalen werkt al met de sleutel die je hebt ingevuld; dit is een tweede koppeling."
_KOPPEL_URL = reverse("payments:mollie_oauth_start")
_SLEUTEL = "test_Q7zkLm93xVbPa4RtY2nWs8dHcJ5uE6"  # noqa: S105 - verzonnen testwaarde


class UitbetalingenViewTests(FrozenTimeMixin, MadeFlowTestCase):
    def _set_token(self, token: str = "access_test") -> None:  # noqa: S107
        ps, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        ps.mollie_settlements_token = token
        ps.save(update_fields=["mollie_settlements_token"])

    def _payout(
        self,
        *,
        sid: str,
        recon: str = MolliePayout.RECON_SLUIT,
        net: str = "100.00",
        unexplained: str = "0.00",
        facturen: list[dict[str, str]] | None = None,
        tenant: Any = None,
    ) -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=tenant or self.tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal(net),
            reconciliation_status=recon,
            unexplained_amount=Decimal(unexplained),
            settled_at=timezone.make_aware(datetime(2026, 6, 1, 12, 0)),
            periods={"reconciliation": {"facturen": facturen}} if facturen else {},
        )

    def test_owner_gets_200(self) -> None:
        self._set_token()
        self.assertEqual(self.client.get(_URL).status_code, 200)

    def test_anonymous_redirected_to_login(self) -> None:
        resp = Client().get(_URL)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)  # type: ignore[attr-defined]

    def test_lower_role_forbidden(self) -> None:
        emp = get_user_model().objects.create_user(username="emp", password="x")  # noqa: S106
        TenantStaff.objects.create(user=emp, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE)
        client = Client()
        client.login(username="emp", password="x")  # noqa: S106
        self.assertEqual(client.get(_URL).status_code, 403)

    def _set_key(self, tenant: Any = None, key: str = _SLEUTEL) -> None:
        tenant = tenant or self.tenant
        tenant.mollie_api_key = key
        tenant.save(update_fields=["mollie_api_key"])

    def test_not_coupled_state(self) -> None:
        # Geen sleutel en niet gekoppeld: de uitleg, zonder de zin over de sleutel en
        # zonder knop (de koppelkaart bestaat alleen met een eigen sleutel, besluit 1a).
        resp = self.client.get(_URL)
        self.assertContains(resp, _KOP)
        self.assertContains(resp, _UITLEG)
        self.assertNotContains(resp, _SLEUTEL_ZIN)
        self.assertNotContains(resp, _KOPPEL_URL)
        self.assertContains(resp, "Naar instellingen")

    def test_not_coupled_with_key_names_the_missing_connection(self) -> None:
        self._set_key()
        resp = self.client.get(_URL)
        self.assertContains(resp, _KOP)
        self.assertContains(resp, _UITLEG)
        self.assertContains(resp, _SLEUTEL_ZIN)
        self.assertContains(resp, f'href="{_KOPPEL_URL}"')
        self.assertContains(resp, "Verbind met Mollie")
        self.assertContains(resp, "Naar instellingen")

    def test_key_never_in_response(self) -> None:
        # Alleen een ja/nee-vlag gaat naar de template; geen deel van de sleutel in de pagina.
        self._set_key()
        for gekoppeld in (False, True):
            if gekoppeld:
                self._set_token()
            resp = self.client.get(_URL)
            self.assertNotIn("mollie_api_key", resp.context)
            self.assertIs(resp.context["mollie_key_set"], True)
            html = resp.content.decode()
            self.assertNotIn(_SLEUTEL, html)
            self.assertNotIn(_SLEUTEL[-4:], html)

    def test_coupled_shows_neither_text_nor_button(self) -> None:
        self._set_key()
        self._set_token()
        resp = self.client.get(_URL)
        self.assertNotContains(resp, _KOP)
        self.assertNotContains(resp, _UITLEG)
        self.assertNotContains(resp, _SLEUTEL_ZIN)
        self.assertNotContains(resp, _KOPPEL_URL)

    def test_other_tenant_key_does_not_change_message(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-sleutel")
        self._set_key(other)
        resp = self.client.get(_URL)
        self.assertIs(resp.context["mollie_key_set"], False)
        self.assertNotContains(resp, _SLEUTEL_ZIN)
        self.assertNotContains(resp, _KOPPEL_URL)

    def test_key_flag_adds_no_query(self) -> None:
        # De tenant is al geladen: de vlag kost geen extra query.
        self.client.get(_URL)
        with CaptureQueriesContext(connection) as zonder:
            self.client.get(_URL)
        self._set_key()
        with CaptureQueriesContext(connection) as met:
            self.client.get(_URL)
        self.assertEqual(len(met), len(zonder))

    def test_empty_state_when_coupled(self) -> None:
        self._set_token()
        self.assertContains(self.client.get(_URL), "Nog geen uitbetalingen")

    def test_coupled_state_via_oauth_creds(self) -> None:
        # Geen plak-token, wel OAuth-creds -> coupled True via is_mollie_connected.
        ps, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", "acc_oauth")
        ps.save(update_fields=["mollie_oauth_credentials"])
        resp = self.client.get(_URL)
        self.assertNotContains(resp, _KOP)
        self.assertContains(resp, "Nog geen uitbetalingen")

    def test_lists_own_payout_status(self) -> None:
        self._set_token()
        self._payout(sid="stl_mine", net="500.00")
        self.assertContains(self.client.get(_URL), "Sluit")

    def test_factuur_regel_zichtbaar_in_detail(self) -> None:
        self._set_token()
        self._payout(
            sid="stl_inv",
            net="138.00",
            facturen=[{"nummer": "KRS-2026-0031", "bedrag": "138.00"}],
        )
        resp = self.client.get(_URL)
        self.assertContains(resp, "Facturen in deze uitbetaling")
        self.assertContains(resp, "Factuur KRS-2026-0031")
        self.assertContains(resp, "138,00")  # NL-formaat

    def test_geen_facturen_geen_factuur_blok(self) -> None:
        self._set_token()
        self._payout(sid="stl_plain", net="100.00")
        self.assertNotContains(self.client.get(_URL), "Facturen in deze uitbetaling")

    def test_factuur_regel_geen_extra_query(self) -> None:
        # De factuur-regels komen uit het al-opgehaalde record -> query-budget blijft 16.
        self._set_token()
        self._payout(
            sid="stl_inv",
            net="138.00",
            facturen=[{"nummer": "KRS-2026-0031", "bedrag": "138.00"}],
        )
        self.client.get(_URL)  # warmup: brandkit/settings + zijbalk-cache vullen
        with self.assertNumQueries(_LIST_QUERY_BUDGET):
            self.client.get(_URL)

    def test_onverklaard_zonder_dag_toont_verschil_vangnet(self) -> None:
        # Een onverklaard verschil dat niet op een webshop-dag zit (factuur-only
        # payout) blijft zichtbaar via de vangnet-regel - nooit een onzichtbaar bedrag.
        self._set_token()
        self._payout(
            sid="stl_inv_off",
            recon=MolliePayout.RECON_ONVERKLAARD,
            net="130.00",
            unexplained="8.00",
            facturen=[{"nummer": "KRS-2026-0031", "bedrag": "138.00"}],
        )
        resp = self.client.get(_URL)
        self.assertContains(resp, "Onverklaard verschil")
        self.assertContains(resp, "8,00")  # NL-formaat, bedrag zichtbaar in het detail

    def test_cumulatief_teller_shows_unexplained_this_year(self) -> None:
        self._set_token()
        self._payout(
            sid="stl_o", recon=MolliePayout.RECON_ONVERKLAARD, net="90.00", unexplained="-12.50"
        )
        resp = self.client.get(_URL)
        self.assertContains(resp, "Onverklaard dit jaar")
        self.assertContains(resp, "12,50")  # NL-formaat (USE_L10N, nl-nl)

    def test_invalid_page_falls_back_no_500(self) -> None:
        self._set_token()
        self._payout(sid="stl1")
        for query in ["?page=abc", "?page=999", "?page=0"]:
            self.assertEqual(self.client.get(_URL + query).status_code, 200)

    def test_tenant_isolation_other_payout_not_shown(self) -> None:
        self._set_token()
        self._payout(sid="stl_mine", net="111.00")
        other = Tenant.objects.create(
            name="Andere", slug="andere-po", domain="andere-po.nl", domain_verified=True
        )
        self._payout(sid="stl_theirs", net="999.00", tenant=other)
        resp = self.client.get(_URL)
        self.assertContains(resp, "111,00")  # NL-formaat
        self.assertNotContains(resp, "999,00")

    def test_list_view_no_n_plus_one_over_payouts(self) -> None:
        self._set_token()
        self._payout(sid="stl1")
        self._payout(sid="stl2")
        self.client.get(_URL)  # warmup: brandkit/settings worden eenmalig aangemaakt
        with self.assertNumQueries(_LIST_QUERY_BUDGET):
            self.client.get(_URL)
        # Meer payouts -> hetzelfde aantal queries (de dag-aggregaten staan op het
        # record, geen N+1).
        self._payout(sid="stl3")
        self._payout(sid="stl4")
        with self.assertNumQueries(_LIST_QUERY_BUDGET):
            self.client.get(_URL)


# Vast query-budget van de lijst-view: de eigen view-queries (token + count + page
# + cumulatief) plus de vaste backoffice-chrome (sessie/user/tenant/brandkit/
# belletje). Constant ongeacht het aantal payouts (de dag-aggregaten staan op het
# record). Gepind na meting (warme request, na brandkit-aanmaak).
# 21 -> 16: de zijbalk-tellers worden sinds de lijstpaginas-performance-merge per
# tenant gecachet (60s, key sidebar_counts:<tenant_id>); de warmup-request vult die
# cache, dus de gemeten request doet 0 zijbalk-queries i.p.v. 5.
# 16 -> 17: de pages-navigatie (pages.context_processors) doet 1 vaste query voor het
# navmenu (is_active + show_in_nav). Die kwam na het pinnen op 16 erbij; nog steeds
# constant ongeacht het aantal payouts, dus de n+1-bewaking blijft intact.
# Drie vaste sessiegeneratiechecks; de payout-flatness blijft gelijk.
_LIST_QUERY_BUDGET = 20
