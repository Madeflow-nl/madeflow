"""De integriteitscheck in vier talen (BO04T114 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.models import IntegrityCheckResult, IntegrityCheckRun
from orders.tests_language_hulp import BestellingTaalTestCase

PAGINA = {
    "nl": ("Integriteitscheck</h1>", "Laatste check: ", "· Laatste schone check: ")
    + (">Check nu draaien<", ">Waarschuwing<", ">Beschrijving<", ">FOUT<", ">WARN<", ">INFO<")
    + ("... en 2 meer", ">Historie<", ">Warn<", ">Fail<", "Check duurt langer dan verwacht"),
    "en": ("Integrity check</h1>", "Last check: ", "· Last clean check: ")
    + (">Run check now<", ">Warning<", ">Description<", ">ERROR<", ">WARN<", ">INFO<")
    + ("... and 2 more", ">History<", ">Warn<", ">Fail<", "The check is taking longer than"),
    "de": ("Integritätsprüfung</h1>", "Letzte Prüfung: ", "· Letzte saubere Prüfung: ")
    + (">Prüfung jetzt starten<", ">Warnung<", ">Beschreibung<", ">FEHLER<", ">WARN<")
    + ("... und 2 weitere", ">Verlauf<", ">Warn.<", ">Fehl.<", "Die Prüfung dauert länger"),
    "fr": ("Contrôle d’intégrité</h1>", "Dernier contrôle : ", "· Dernier contrôle sans")
    + (">Lancer le contrôle maintenant<", ">Avertissement<", ">ERREUR<", ">AVERT.<")
    + ("... et 2 de plus", ">Historique<", ">Avert.<", ">Échec<", "Le contrôle prend plus"),
}
ALLEEN_NL = ("Integriteitscheck<", ">Historie<", "... en 2 meer", ">Check nu draaien<")


@override_settings(ALLOWED_HOSTS=["*"])
class IntegriteitTaalTests(BestellingTaalTestCase):
    def test_overzicht_per_taal(self) -> None:
        for check_id, status, aantal in (
            ("a", "ok", 0),
            ("b", "fail", 7),
            ("c", "warn", 0),
            ("d", "info", 0),
        ):
            IntegrityCheckResult.objects.create(
                tenant=self.tenant,
                check_id=check_id,
                status=status,
                label=f"Check {check_id}",
                message="Bericht",
                detail_count=aantal,
                details_json=[f"regel {i}" for i in range(aantal)],
            )
        IntegrityCheckRun.objects.create(
            tenant=self.tenant, ok_count=1, warn_count=1, fail_count=1, score=33
        )
        for taal, regels in PAGINA.items():
            html = self.pagina(taal, reverse("orders:reports_integrity"))
            self.assertEqual([r for r in regels if r not in html], [], taal)
            if taal != "nl":
                self.assertEqual([t for t in ALLEEN_NL if t in html], [], taal)
