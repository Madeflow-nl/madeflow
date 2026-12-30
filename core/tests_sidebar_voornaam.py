"""Tests voor de voornaam-weergave in de backoffice-sidebar (COMMIT_2).

De sidebar leeft in `templates/base.html`; we renderen een gewone backoffice-
pagina (klantenlijst) als ingelogde medewerker en lezen de getoonde naam uit
`.sidebar-user-name`. Toont `user.first_name`, met fallback volledige naam ->
username.
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase


class SidebarVoornaamTests(MadeFlowTestCase):
    """De sidebar toont de voornaam, met fallback naar volledige naam / username."""

    def _sidebar_name(self) -> str:
        """Lees de getoonde naam uit de .sidebar-user-name span (base.html)."""
        resp = self.client.get("/customers/")
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        marker = 'class="sidebar-user-name">'
        start = content.index(marker) + len(marker)
        end = content.index("</span>", start)
        return content[start:end].strip()

    def test_voornaam_getoond_in_sidebar(self) -> None:
        """Gezette first_name -> sidebar toont de voornaam (niet de volledige naam)."""
        self.user.first_name = "Sanne"
        self.user.last_name = "Bakker"
        self.user.save(update_fields=["first_name", "last_name"])
        self.assertEqual(self._sidebar_name(), "Sanne")

    def test_fallback_naar_volledige_naam_zonder_voornaam(self) -> None:
        """Lege first_name -> fallback naar de volledige naam (get_full_name)."""
        self.user.first_name = ""
        self.user.last_name = "Bakker"
        self.user.save(update_fields=["first_name", "last_name"])
        self.assertEqual(self._sidebar_name(), "Bakker")

    def test_fallback_naar_username_zonder_naam(self) -> None:
        """Lege first_name + lege achternaam -> fallback naar de username."""
        self.user.first_name = ""
        self.user.last_name = ""
        self.user.save(update_fields=["first_name", "last_name"])
        self.assertEqual(self._sidebar_name(), "testuser")
