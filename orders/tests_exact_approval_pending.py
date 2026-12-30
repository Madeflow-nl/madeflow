"""Slot op een koppeling die de boekhouder legde (PLAN_BOEKHOUDWIZARD V6a, 3 dec 2026).

Iemand met een gelekte code kan zijn eigen Exact aan een zaak hangen. Tot de eigenaar de
administratie bevestigt mag er daarom niets naar Exact, ook niet als de rest van de inrichting af is.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from unittest import mock

from django.conf import settings

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.accounting_disconnect import disconnect
from orders.services.accounting_sync import get_accounting_config
from orders.services.providers import exact_client
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

_RAW = "orders.services.providers.exact_client.raw_request"


class ApprovalPendingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            approval_pending=True,
            credentials={"division": DIVISION},
            books_from=date(2027, 1, 1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)  # inrichting compleet: alleen het slot houdt het nog tegen
        self.config.refresh_from_db()

    def test_slot_wacht_als_een_inrichting_die_nog_niet_af_is(self) -> None:
        """Koude blik 4 dec, 2: wachten (pending) in plaats van overslaan (skipped)."""
        from orders.services.providers.registry import provider_for

        self.assertEqual(get_accounting_config(self.tenant), self.config)
        missing = provider_for(self.config).setup_missing(self.config)
        self.assertEqual(missing, [exact_client.APPROVAL_PENDING])
        AccountingConfig.objects.update(approval_pending=False)
        self.config.refresh_from_db()
        self.assertEqual(provider_for(self.config).setup_missing(self.config), [])

    def test_elke_schrijfactie_weigert_zonder_aanroep(self) -> None:
        acties = (
            lambda: exact_client.post(self.config, "salesentry/SalesEntries", {}),
            lambda: exact_client.put(self.config, "salesentry/SalesEntries", {}),
            lambda: exact_client.delete(self.config, "documents/Documents"),
        )
        with mock.patch(_RAW) as raw:
            for actie in acties:
                with self.assertRaisesMessage(
                    exact_client.ExactRejected, exact_client.APPROVAL_PENDING
                ):
                    actie()
        raw.assert_not_called()

    def test_lezen_mag_wel(self) -> None:
        """De boekhouder moet rekeningen kunnen kiezen en de rechten laten controleren."""
        answer = mock.Mock(status_code=200, text="x", json=lambda: {"d": {"results": []}})
        with (
            mock.patch(_RAW, return_value=answer),
            mock.patch("orders.services.providers.exact_client.get_headers", return_value={}),
        ):
            self.assertEqual(exact_client.get_rows(self.config, "financial/Journals"), [])

    def test_alleen_de_client_schrijft_naar_exact(self) -> None:
        """Een nieuw bestand dat buiten de client om schrijft zou het slot overslaan."""
        direct = re.compile(r"raw_request\(|_call\(config, \"(POST|PUT|DELETE)")
        bestanden = Path(settings.BASE_DIR, "orders").rglob("*exact*.py")
        treffers = [
            pad.name
            for pad in bestanden
            if "tests" not in pad.name
            and pad.name != "exact_client.py"
            and direct.search(pad.read_text(encoding="utf-8"))
        ]
        self.assertEqual(treffers, [])

    def test_ontkoppelen_haalt_het_slot_weg(self) -> None:
        disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        self.assertFalse(self.config.approval_pending)

    def test_bestaande_koppelingen_blijven_boeken(self) -> None:
        other = AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="moneybird", is_active=True, credentials={}
        )
        self.assertFalse(other.approval_pending)

    def test_eigen_koppeling_van_de_eigenaar_haalt_het_slot_weg(self) -> None:
        """Koude blik 4 dec, 3: koppelt de eigenaar zelf, dan erft hij het slot niet."""
        from django.urls import reverse

        from core.services.oauth_state import ParkedOAuthCallback

        views = "orders.views.accounting_oauth"
        parked = ParkedOAuthCallback(provider="exact", code="c", return_to="settings")
        with (
            mock.patch(f"{views}.claim_oauth_callback", return_value=parked),
            mock.patch(f"{views}.exchange_exact_code", return_value={"access_token": "a"}),
            mock.patch(f"{views}.connect_exact", return_value=True),
            mock.patch("orders.services.providers.exact_rights.check_rights_after_connect"),
        ):
            self.client.get(reverse("orders:accounting_oauth_finish", args=["exact"]) + "?k=x")
        self.config.refresh_from_db()
        self.assertFalse(self.config.approval_pending)
