"""Een receptversie die de massabalans of trace niet kon doorrekenen, staat op het scherm (koude blik
dff5e9997 laag 5); tot 9 dec 2026 stond het alleen in het serverlog."""

from __future__ import annotations

from unittest import mock

from django.urls import reverse

from core.test_base import AgendaEnBioAanMixin
from sourcing.pdf.massabalans_pdf import build_massabalans_pdf
from sourcing.services.versiefouten import meld_versiefout, verzamel_versiefouten
from sourcing.tests.test_services_massabalans_versie import INGANG, VersieOpzet

KAPOT = "recipes.services.recept_versie_dag.versiestand_van"
MELDING = "Niet met de receptversie van die dag gerekend"


class VersiefoutMeldingTests(AgendaEnBioAanMixin, VersieOpzet):
    def setUp(self) -> None:
        super().setUp()
        self.versie = self._nieuwe_versie()
        self._bestel(INGANG)

    def test_verzamelaar_onthoudt_elke_versie_een_keer(self) -> None:
        with verzamel_versiefouten() as fouten:
            meld_versiefout([self.versie])
            meld_versiefout([self.versie])
        self.assertEqual(fouten, [f"{self.recipe.name} v{self.versie.nummer}"])
        meld_versiefout([self.versie])  # buiten een blok: alleen de log, geen fout
        self.assertEqual(len(fouten), 1)

    def test_massabalans_toont_de_versie_die_niet_door_te_rekenen_was(self) -> None:
        url = reverse("sourcing:massabalans_page")
        dag = INGANG.isoformat()
        with mock.patch(KAPOT, side_effect=RuntimeError("kapot")):
            resp = self.client.get(url, {"preset": "aangepast", "van": dag, "tot": dag})
        self.assertContains(resp, MELDING)
        self.assertContains(resp, f"{self.recipe.name} v{self.versie.nummer}")

    def test_zonder_fout_geen_melding(self) -> None:
        dag = INGANG.isoformat()
        resp = self.client.get(
            reverse("sourcing:massabalans_page"), {"preset": "aangepast", "van": dag, "tot": dag}
        )
        self.assertNotContains(resp, MELDING)

    def test_trace_toont_de_versie_die_niet_door_te_rekenen_was(self) -> None:
        with mock.patch(KAPOT, side_effect=RuntimeError("kapot")):
            resp = self.client.get(
                reverse("sourcing:trace_page"),
                {"product": str(self.product.pk), "bakdag": INGANG.isoformat()},
            )
        self.assertContains(resp, MELDING)


class VersiefoutInExportEnArchiefTests(AgendaEnBioAanMixin, VersieOpzet):
    """Koude blik 9453906d4, laag 7: de waarschuwing stond alleen op de pagina; het SKAL-archief
    (ook via de cron) en de CSV- en PDF-export misten hem."""

    def setUp(self) -> None:
        super().setUp()
        self.versie = self._nieuwe_versie()
        self._bestel(INGANG)
        self.naam = f"{self.recipe.name} v{self.versie.nummer}"
        self.periode = {
            "preset": "aangepast",
            "van": INGANG.isoformat(),
            "tot": INGANG.isoformat(),
        }

    def test_csv_noemt_de_versie(self) -> None:
        with mock.patch(KAPOT, side_effect=RuntimeError("kapot")):
            resp = self.client.get(reverse("sourcing:massabalans_export_csv"), self.periode)
        tekst = resp.content.decode("utf-8-sig")
        self.assertIn(MELDING, tekst)
        self.assertIn(self.naam, tekst)

    def test_csv_zonder_fout_zonder_melding(self) -> None:
        resp = self.client.get(reverse("sourcing:massabalans_export_csv"), self.periode)
        self.assertNotIn(MELDING, resp.content.decode("utf-8-sig"))

    def test_pdf_en_archief_geven_de_versie_door(self) -> None:
        from sourcing.services import massabalans_archief

        echte = build_massabalans_pdf
        gezien: list[object] = []

        def bouw(*args: object, **kwargs: object) -> bytes:
            gezien.append(kwargs.get("versiefouten"))
            return echte(*args, **kwargs)  # type: ignore[arg-type]

        with (
            mock.patch(KAPOT, side_effect=RuntimeError("kapot")),
            mock.patch.object(massabalans_archief, "build_massabalans_pdf", side_effect=bouw),
        ):
            archief = massabalans_archief.archiveer_massabalans(self.tenant, INGANG, INGANG)
        self.assertIsNotNone(archief)
        self.assertEqual(gezien, [[self.naam]])

    def test_pdf_export_geeft_de_versie_door(self) -> None:
        from sourcing import views_massabalans

        echte = build_massabalans_pdf
        gezien: list[object] = []

        def bouw(*args: object, **kwargs: object) -> bytes:
            gezien.append(kwargs.get("versiefouten"))
            return echte(*args, **kwargs)  # type: ignore[arg-type]

        with (
            mock.patch(KAPOT, side_effect=RuntimeError("kapot")),
            mock.patch.object(views_massabalans, "build_massabalans_pdf", side_effect=bouw),
        ):
            resp = self.client.get(reverse("sourcing:massabalans_export_pdf"), self.periode)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(gezien, [[self.naam]])

    def test_versiefout_tekst(self) -> None:
        from sourcing.services.versiefouten import versiefout_tekst

        self.assertEqual(versiefout_tekst([]), "")
        self.assertIn("Brood v3, Spijs v2", versiefout_tekst(["Brood v3", "Spijs v2"]))
