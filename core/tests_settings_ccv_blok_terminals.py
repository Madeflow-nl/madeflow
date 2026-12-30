"""Het terminaldeel van het CCV-blok: lijst en koppelformulier (CCV_7c)."""

from __future__ import annotations

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, TenantPaymentSettings


class CcvBlokTerminalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def html(self) -> str:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def zet_sleutel(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(
            ccv_api_key="t_nepsleutel", ccv_api_key_checked_at=timezone.now()
        )

    def terminal(self, tenant, location, terminal_id: str, label: str) -> MollieTerminal:  # type: ignore[no-untyped-def]
        return MollieTerminal.objects.create(
            tenant=tenant,
            provider=MollieTerminal.PROVIDER_CCV,
            mollie_terminal_id=terminal_id,
            management_system_id="MS-0001",
            label=label,
            location=location,
        )

    def test_zonder_sleutel_blijft_het_koppelformulier_dicht(self) -> None:
        html = self.html()

        self.assertIn("Sla eerst een sleutel op.", html)
        self.assertNotIn('id="ccv-terminal-id"', html)
        self.assertNotIn("Gekoppelde CCV-terminals", html)

    def test_met_sleutel_staat_het_koppelformulier_er_met_alle_velden(self) -> None:
        self.zet_sleutel()

        html = self.html()

        for veld in (
            "ccv-terminal-id",
            "ccv-ms-id",
            "ccv-naam",
            "ccv-locatie",
            "ccv-ip",
            "ccv-poort",
        ):
            with self.subTest(veld=veld):
                self.assertIn(f'id="{veld}"', html)
        self.assertIn(reverse("core:ccv_terminal_koppel"), html)
        self.assertIn("Nog geen CCV-terminal gekoppeld.", html)
        self.assertIn('id="pinterminal-locations"', html)

    def test_gekoppelde_terminal_staat_in_de_lijst_met_eigen_ontkoppelknop(self) -> None:
        self.zet_sleutel()
        terminal = self.terminal(self.tenant, self.location, "T-0001", "Toonbank rechts")

        html = self.html()

        self.assertIn("Toonbank rechts", html)
        self.assertIn("Terminal-id T-0001", html)
        self.assertIn("Locatie: Winkel", html)
        self.assertIn(reverse("core:ccv_terminal_ontkoppel", kwargs={"pk": terminal.pk}), html)
        self.assertNotIn(reverse("core:pinterminal_ontkoppel", kwargs={"pk": terminal.pk}), html)

    def test_terminal_van_een_andere_bakkerij_staat_er_niet(self) -> None:
        self.zet_sleutel()
        elders = PickupLocation.objects.create(tenant=self.other_tenant, name="Elders")
        self.terminal(self.other_tenant, elders, "T-9999", "Vreemde terminal")

        html = self.html()

        self.assertNotIn("Vreemde terminal", html)
        self.assertNotIn("T-9999", html)

    def test_naam_met_html_wordt_ontsnapt(self) -> None:
        self.zet_sleutel()
        self.terminal(self.tenant, self.location, "T-0002", "<script>x</script>")

        self.assertNotIn("<script>x</script>", self.html())
