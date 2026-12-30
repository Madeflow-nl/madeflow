"""Tests voor de Mollie Terminals-API discovery-service (mollie-pinterminal COMMIT_3).

Dekt de fail-closed key-eis (tenant zonder eigen key → geweigerd, geen globale
fallback — leunt op COMMIT_1), de normalisatie van ``terminals.list()``, de
tenant-scoping van de ``last_status``-sync, en de API-fout → ``TerminalDiscoveryError``
(nooit een lege "alles ok"-lijst). De Mollie-client is volledig gemockt.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from mollie.api.error import Error as MollieError

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal
from payments.services_terminal import TerminalDiscoveryError, discover_terminals

# PaymentService bouwt de client met deze klasse; hier mocken we de hele client.
_CLIENT = "payments.services.MollieClient"


def _page(items: list[Any]) -> MagicMock:
    """Mock Mollie-PaginationList: itereerbaar, één pagina."""
    page = MagicMock()
    page.__iter__.side_effect = lambda: iter(items)
    page.has_next.return_value = False
    return page


def _term(
    *,
    id: str,
    status: str = "active",
    brand: str = "PAX",
    model: str = "A920",
    description: str = "",
) -> MagicMock:
    """Mock één Mollie Terminal-object met de velden die discovery uitleest."""
    return MagicMock(id=id, status=status, brand=brand, model=model, description=description)


class DiscoverTerminalsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "live_eigenkey"
        self.tenant.save(update_fields=["mollie_api_key"])

    @override_settings(MOLLIE_API_KEY="live_globale_fallback")
    def test_tenant_zonder_eigen_key_wordt_geweigerd_geen_globale_fallback(self) -> None:
        """Geen eigen key → geweigerd, óók al staat de globale key gezet (geen fallback)."""
        self.other_tenant.mollie_api_key = ""
        self.other_tenant.save(update_fields=["mollie_api_key"])
        with self.assertRaises(ImproperlyConfigured):
            discover_terminals(self.other_tenant)

    def test_normaliseert_terminals_lijst(self) -> None:
        with patch(_CLIENT) as mock_client_cls:
            client = mock_client_cls.return_value
            client.terminals.list.return_value = _page(
                [
                    _term(
                        id="term_1",
                        description="Toonbank",
                        brand="PAX",
                        model="A920",
                        status="active",
                    )
                ]
            )
            result = discover_terminals(self.tenant)

        self.assertEqual(len(result), 1)
        terminal = result[0]
        self.assertEqual(terminal.terminal_id, "term_1")
        self.assertEqual(terminal.label, "Toonbank")
        self.assertEqual(terminal.brand, "PAX")
        self.assertEqual(terminal.model, "A920")
        self.assertEqual(terminal.status, "active")
        self.assertEqual(terminal.mode, MollieTerminal.MODE_LIVE)

    def test_mode_volgt_uit_test_key_prefix(self) -> None:
        """Een ``test_``-key → mode test (deterministisch uit het key-voorvoegsel)."""
        self.tenant.mollie_api_key = "test_sleutel"
        self.tenant.save(update_fields=["mollie_api_key"])
        with patch(_CLIENT) as mock_client_cls:
            client = mock_client_cls.return_value
            client.terminals.list.return_value = _page([_term(id="term_t")])
            result = discover_terminals(self.tenant)
        self.assertEqual(result[0].mode, MollieTerminal.MODE_TEST)

    def test_api_fout_wordt_discovery_error_geen_lege_lijst(self) -> None:
        """Mollie-API-fout → nette exceptie, geen lege lijst die als 'alles ok' leest."""
        with patch(_CLIENT) as mock_client_cls:
            client = mock_client_cls.return_value
            client.terminals.list.side_effect = MollieError("boom")
            with self.assertRaises(TerminalDiscoveryError):
                discover_terminals(self.tenant)

    def test_sync_werkt_alleen_eigen_tenant_rij_bij(self) -> None:
        """``last_status``/``last_seen_at`` is tenant-gescoped; de vreemde rij blijft ongemoeid."""
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        other_loc = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        mine = MollieTerminal.objects.create(
            tenant=self.tenant, location=loc, mollie_terminal_id="term_shared"
        )
        theirs = MollieTerminal.objects.create(
            tenant=self.other_tenant, location=other_loc, mollie_terminal_id="term_shared"
        )
        with patch(_CLIENT) as mock_client_cls:
            client = mock_client_cls.return_value
            client.terminals.list.return_value = _page([_term(id="term_shared", status="active")])
            discover_terminals(self.tenant)

        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual(mine.last_status, "active")
        self.assertIsNotNone(mine.last_seen_at)
        self.assertEqual(theirs.last_status, "")  # vreemde tenant ongemoeid
        self.assertIsNone(theirs.last_seen_at)

    def test_discovery_maakt_geen_rijen_aan(self) -> None:
        """Discovery spiegelt alleen; rijen ontstaan pas bij koppelen (COMMIT_4)."""
        with patch(_CLIENT) as mock_client_cls:
            client = mock_client_cls.return_value
            client.terminals.list.return_value = _page([_term(id="term_nieuw")])
            discover_terminals(self.tenant)
        self.assertFalse(MollieTerminal.objects.filter(mollie_terminal_id="term_nieuw").exists())
