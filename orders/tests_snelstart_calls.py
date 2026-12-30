"""De teller van SnelStart-aanroepen en het aanroepbudget van één nachtrun (certificering)."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingEntry, DailyRevenue
from orders.services.accounting_delivery import deliver_daily_revenue
from orders.services.accounting_entries import record_entry
from orders.services.providers import snelstart_calls
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.registry import provider_for

KAS = "94c5a88c-a68d-492e-8c3a-1efd3b1e0b3a"
MEMO = "f5705b59-6ebb-401d-b5f5-0f29cac39051"
LAAG = "7bd53734-a161-462a-861d-2132a0cbc3fa"
PIN = "791d8881-e279-4892-b5bd-11cbd9c480e5"
ONLINE = "11111111-2222-3333-4444-555555555555"
BOEKING_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class CounterTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = MagicMock(tenant_id=self.tenant.pk)

    def test_errors_and_limit_are_counted_apart(self) -> None:
        for status in (200, 201, 400, 429, None):
            snelstart_calls.record(self.config, status)
        counts = snelstart_calls.day_counts(self.tenant.pk, timezone.localdate())
        self.assertEqual(counts, {"total": 5, "errors": 3, "rate_limited": 1})
        line = snelstart_calls.error_line(self.tenant.pk, timezone.localdate())
        self.assertIn("5 aanroepen, 3 fout (60.0%)", line)
        self.assertIn("1 wegens te veel aanroepen", line)

    def test_no_errors_no_line(self) -> None:
        snelstart_calls.record(self.config, 200)
        self.assertEqual(snelstart_calls.error_line(self.tenant.pk, timezone.localdate()), "")

    @patch("orders.services.providers.snelstart_calls.cache.add", side_effect=RuntimeError("weg"))
    def test_counting_never_breaks_a_call(self, _add: Any) -> None:
        snelstart_calls.record(self.config, 200)

    def test_command_shows_the_days(self) -> None:
        snelstart_calls.record(self.config, 200)
        snelstart_calls.record(self.config, 500)
        out = StringIO()
        call_command("snelstart_aanroepen", tenant=self.tenant.slug, dagen=2, stdout=out)
        self.assertIn("Totaal 2 dagen: 2 aanroepen, 1 fout (50.0%).", out.getvalue())


def _resp(status: int, body: Any) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body))


class CallBudgetTests(MadeFlowTestCase):
    """Hoeveel aanroepen kost één dag in de nachtrun? Meer dan het budget is een rode test.

    Budget (24 nov 2026): nieuw boeken 3 (zoeken, boeken, niets meer), al aanwezig 2 (zoeken,
    losse boeking lezen). Het token is hier vers; ververst hij, dan komt er één bij per uur.
    """

    NEW_DAY_BUDGET = 3
    KNOWN_DAY_BUDGET = 2

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            books_from=date(2026, 11, 1),
            list_from=date(2026, 11, 1),
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.JOURNALS_KEY: [
                    {"code": KAS, "name": "Kas", "kind": "Kas", "number": 1000, "active": True},
                    {
                        "code": MEMO,
                        "name": "Memoriaal",
                        "kind": "Memoriaal",
                        "number": 2011,
                        "active": True,
                    },
                ],
                ss.ACCOUNTS_KEY: [
                    {
                        "id": i,
                        "code": c,
                        "name": c,
                        "function": "Diversen",
                        "vat_kinds": k,
                        "active": True,
                    }
                    for i, c, k in (
                        (LAAG, "8010", ["Laag"]),
                        ("7bd53734-a161-462a-861d-2132a0cbc3fb", "8000", ["Hoog"]),
                        (PIN, "1202", ["Geen"]),
                        (ONLINE, "1203", ["Geen"]),
                    )
                ],
                ss.SETUP_KEY: {
                    "revenue_journal": KAS,
                    "receipts_journal": MEMO,
                    "vat": {
                        "0.0900": {"revenue_account": LAAG},
                        "0.2100": {"revenue_account": "7bd53734-a161-462a-861d-2132a0cbc3fb"},
                    },
                    "payment_accounts": {"pin": PIN, "mollie": ONLINE},
                },
            },
        )
        self.row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 11, 20),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            ledger_vat_breakdown=[
                {"ledger_category": "8000", "rate": "0.09", "base": "10.00", "amount": "0.90"}
            ],
            payment_breakdown=[{"method": "contant", "amount": "10.90"}],
        )
        record_entry(self.row)

    def _calls(self) -> int:
        return snelstart_calls.day_counts(self.tenant.pk, timezone.localdate())["total"]

    @patch("orders.services.providers.snelstart.requests.request")
    def test_a_new_day_stays_within_budget(self, request: MagicMock) -> None:
        request.side_effect = [_resp(200, []), _resp(201, {"id": BOEKING_ID})]
        result = deliver_daily_revenue(
            self.row, self.config, provider_for(self.config), origin="night"
        )
        self.assertEqual(result.outcome, "arrived", result.reason)
        self.assertLessEqual(self._calls(), self.NEW_DAY_BUDGET)

    @patch("orders.services.providers.snelstart.requests.request")
    def test_a_known_day_stays_within_budget(self, request: MagicMock) -> None:
        provider = provider_for(self.config)
        entry = AccountingEntry.objects.filter(tenant=self.tenant, source=self.row.pk).first()
        assert entry is not None
        booking = provider.build_list_booking(self.config, entry)
        full = {"id": BOEKING_ID, "dagboek": {"id": KAS}, **booking.payload}
        request.side_effect = [
            _resp(200, [{"id": BOEKING_ID, "dagboek": {"id": KAS}}]),
            _resp(200, full),
        ]
        result = deliver_daily_revenue(self.row, self.config, provider, origin="night")
        self.assertEqual(result.outcome, "arrived", result.reason)
        self.assertLessEqual(self._calls(), self.KNOWN_DAY_BUDGET)


class EndpointCountTests(MadeFlowTestCase):
    """Teller per endpoint voor het verslag bij de certificering (PLAN_BOEKHOUD_SPIEGEL COMMIT_8)."""

    def test_endpoint_uit_de_url(self) -> None:
        from orders.services.providers.snelstart_calls import endpoint_of

        base = "https://b2bapi.snelstart.nl/v2"
        self.assertEqual(
            endpoint_of("GET", f"{base}/grootboekmutaties?$filter=x"), "GET grootboekmutaties"
        )
        self.assertEqual(
            endpoint_of("POST", f"{base}/documenten/Verkoopboekingen"), "POST documenten"
        )
        self.assertEqual(endpoint_of("POST", "https://auth.snelstart.nl/b2b/token"), "POST token")

    def test_per_endpoint_geteld_met_fouten(self) -> None:
        from django.core.cache import cache
        from django.utils import timezone

        from orders.services.providers import snelstart_calls

        cache.clear()
        config = type("C", (), {"tenant_id": self.tenant.pk})()
        snelstart_calls.record(config, 200, endpoint="GET relaties")
        snelstart_calls.record(config, 200, endpoint="GET relaties")
        snelstart_calls.record(config, 500, endpoint="POST relaties")
        counts = snelstart_calls.endpoint_counts(self.tenant.pk, timezone.localdate())
        self.assertEqual(counts["GET relaties"], {"total": 2, "errors": 0})
        self.assertEqual(counts["POST relaties"], {"total": 1, "errors": 1})

    def test_verslag_toont_totaal_en_endpoint(self) -> None:
        from io import StringIO

        from django.core.cache import cache
        from django.core.management import call_command
        from django.utils import timezone

        from orders.services.providers import snelstart_calls

        cache.clear()
        config = type("C", (), {"tenant_id": self.tenant.pk})()
        snelstart_calls.record(config, 201, endpoint="POST kasboekingen")
        today = timezone.localdate().isoformat()
        out = StringIO()
        call_command(
            "snelstart_verslag",
            "--tenant",
            self.tenant.slug,
            "--van",
            today,
            "--tot",
            today,
            stdout=out,
        )
        text = out.getvalue()
        self.assertIn("**Totaal**: 1 aanroepen, 0 fout (0.0%)", text)
        self.assertIn("| `POST kasboekingen` | schrijven | 1 | 0 |", text)
        self.assertIn("## Eindtoets per maand", text)
