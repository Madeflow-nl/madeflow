"""Tests voor de voornaam-weergave in de kassa-topbar (COMMIT_2).

De kassa-landing leeft op `kassa.urls` (host-routing via `TenantRoutingMiddleware`);
de tests sturen daarom een expliciete `HTTP_HOST` (`kassa.<tenant.domain>`) mee.
De topbar toont `user.first_name`, met fallback volledige naam -> username.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class KassaTopbarVoornaamTests(MadeFlowTestCase):
    """De topbar toont de voornaam, met fallback naar volledige naam / username."""

    def setUp(self) -> None:
        super().setUp()
        # Geef de tenant een domein zodat kassa.<domain> naar kassa.urls routeert.
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        # In-memory domain-map kan stale zijn van een vorige test.
        TenantRoutingMiddleware.invalidate_cache()

    def _login_cashier(self, *, first_name: str, last_name: str = "") -> Client:
        user = User.objects.create_user(
            username="balie@testbakkerij.nl",
            password="cashierpass",  # noqa: S106
            first_name=first_name,
            last_name=last_name,
        )
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        client = Client()
        client.login(username="balie@testbakkerij.nl", password="cashierpass")
        return client

    def _topbar_name(self, client: Client) -> str:
        """Lees de getoonde naam uit de .k-cashier-name span van de topbar."""
        response = client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        marker = 'class="k-cashier-name">'
        start = content.index(marker) + len(marker)
        end = content.index("</span>", start)
        return content[start:end].strip()

    def test_voornaam_getoond_in_topbar(self) -> None:
        """Gezette first_name -> topbar toont de voornaam (niet de volledige naam)."""
        client = self._login_cashier(first_name="Sanne", last_name="Bakker")
        self.assertEqual(self._topbar_name(client), "Sanne")

    def test_fallback_naar_volledige_naam_zonder_voornaam(self) -> None:
        """Lege first_name -> fallback naar de volledige naam (get_full_name)."""
        client = self._login_cashier(first_name="", last_name="Bakker")
        self.assertEqual(self._topbar_name(client), "Bakker")

    def test_fallback_naar_username_zonder_naam(self) -> None:
        """Lege first_name + lege achternaam -> fallback naar de username."""
        client = self._login_cashier(first_name="", last_name="")
        self.assertEqual(self._topbar_name(client), "balie@testbakkerij.nl")
