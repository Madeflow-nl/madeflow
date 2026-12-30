"""Tests voor de levering-intake-service + de parse_pakbon-worker (sourcing C4a)."""

from __future__ import annotations

import tempfile
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelControleStatus,
    Supplier,
)
from sourcing.services.levering_intake import (
    apply_extractie_to_levering,
    gelezen_leveringsdatum,
)
from sourcing.services.leveringen_overzicht import leveringen_voor_overzicht
from sourcing.services.pakbon_extract import (
    MODEL,
    PakbonExtractError,
    PakbonExtractie,
    PakbonRegel,
)
from sourcing.services.pakbon_prompt import PROMPT_VERSION


class ApplyExtractieTests(MadeFlowTestCase):
    def test_apply_creates_regels_and_supplier(self) -> None:
        """Een leesbare extractie wordt regels + een (nieuwe) leverancier."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Meneba C4",
            leveringsdatum="2026-06-14",
            leesbaar=True,
            regels=[PakbonRegel("Tarwebloem", 25.0, "kg", True, True)],
        )

        count = apply_extractie_to_levering(levering, extractie)

        self.assertEqual(count, 1)
        levering.refresh_from_db()
        self.assertIsNotNone(levering.supplier)
        assert levering.supplier is not None
        self.assertEqual(levering.supplier.name, "Meneba C4")
        regel = levering.regels.get()
        self.assertEqual(regel.ruwe_naam, "Tarwebloem")
        self.assertIsNone(regel.ingredient)  # match komt in C5

    def test_apply_normaliseert_regels(self) -> None:
        """De opschoonstap haalt inhoud uit de naam en past document-bio toe vóór opslag."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Graanbroeders",
            leveringsdatum=None,
            leesbaar=True,
            document_bio=True,
            regels=[PakbonRegel("Tarwebloem 25kg", None, "", False, True)],
        )

        apply_extractie_to_levering(levering, extractie)

        regel = levering.regels.get()
        self.assertEqual(regel.ruwe_naam, "Tarwebloem")
        self.assertTrue(regel.is_organic)  # via document_bio
        self.assertEqual(regel.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(regel.inhoud_eenheid, "kg")

    def test_unreadable_creates_no_regels(self) -> None:
        """Fail-closed: onleesbaar -> geen regels (foto blijft bewijs)."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier=None, leveringsdatum=None, leesbaar=False, regels=[]
        )

        count = apply_extractie_to_levering(levering, extractie)

        self.assertEqual(count, 0)
        self.assertEqual(levering.regels.count(), 0)

    def test_apply_is_idempotent(self) -> None:
        """Herdraaien vervangt regels (geen duplicaten)."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="X",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Bloem", 1.0, "kg", False, True)],
        )

        apply_extractie_to_levering(levering, extractie)
        apply_extractie_to_levering(levering, extractie)

        self.assertEqual(levering.regels.count(), 1)

    def test_apply_sets_inhoud_and_price_suggestions_not_netto(self) -> None:
        """De AI-suggesties landen op de regel; netto_gewicht_g blijft leeg (fail-closed)."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Graanbroeders",
            leveringsdatum="2026-06-16",
            leesbaar=True,
            regels=[
                PakbonRegel(
                    ruwe_naam="Tarwebloem BIO 25kg",
                    hoeveelheid=12.0,
                    eenheid="stuks",
                    is_organic=True,
                    zeker=True,
                    inhoud_per_stuk=25.0,
                    inhoud_eenheid="kg",
                    prijs=18.5,
                    prijs_soort="per_kg",
                )
            ],
        )

        apply_extractie_to_levering(levering, extractie)

        regel = levering.regels.get()
        self.assertEqual(regel.inhoud_per_stuk, Decimal("25"))
        self.assertEqual(regel.inhoud_eenheid, "kg")
        self.assertEqual(regel.inkoopprijs, Decimal("18.5"))
        self.assertEqual(regel.prijs_soort, "per_kg")
        self.assertIsNone(regel.netto_gewicht_g)  # AI-gok telt nooit als netto

    def test_apply_drops_unknown_prijs_soort(self) -> None:
        """Fail-closed: een onbekende prijs-soort wordt leeg opgeslagen (geen garbage)."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="X",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Bloem", 1.0, "kg", False, True, prijs=2.0, prijs_soort="per_ons")],
        )

        apply_extractie_to_levering(levering, extractie)

        self.assertEqual(levering.regels.get().prijs_soort, "")

    def test_apply_without_suggestions_leaves_fields_empty(self) -> None:
        """Een regel zonder inhoud/prijs -> velden leeg, geen crash (fail-closed)."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="X",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Doos vormpjes", 3.0, "dozen", False, True)],
        )

        apply_extractie_to_levering(levering, extractie)

        regel = levering.regels.get()
        self.assertIsNone(regel.inhoud_per_stuk)
        self.assertEqual(regel.inhoud_eenheid, "")
        self.assertIsNone(regel.inkoopprijs)
        self.assertEqual(regel.prijs_soort, "")
        self.assertIsNone(regel.netto_gewicht_g)


class GelezenLeveringsdatumTests(FrozenTimeMixin, MadeFlowTestCase):
    """De datum van de bon telt, maar alleen als hij te vertrouwen is."""

    def test_gewone_datum_uit_het_verleden(self) -> None:
        self.assertEqual(gelezen_leveringsdatum("2026-05-01"), date(2026, 5, 1))

    def test_datum_in_de_toekomst_telt_niet(self) -> None:
        """Een verkeerd gelezen jaartal mag de levering niet vooruit schuiven."""
        self.assertIsNone(gelezen_leveringsdatum("2027-01-01"))

    def test_absurd_oude_datum_telt_niet(self) -> None:
        self.assertIsNone(gelezen_leveringsdatum("2019-03-02"))

    def test_onleesbare_datum_telt_niet(self) -> None:
        self.assertIsNone(gelezen_leveringsdatum("14 juni"))

    def test_lege_datum_telt_niet(self) -> None:
        self.assertIsNone(gelezen_leveringsdatum(None))


class IntakeLeveringsdatumTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_datum_van_de_bon_wint_van_de_uploaddag(self) -> None:
        """Een pakbon van vorige maand hoort in de massabalans van vorige maand."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Landgoud",
            leveringsdatum="2026-04-20",
            leesbaar=True,
            regels=[PakbonRegel("Tarwebloem", 25.0, "kg", True, True)],
        )

        apply_extractie_to_levering(levering, extractie)

        levering.refresh_from_db()
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 20))

    def test_zonder_bruikbare_datum_blijft_de_default_staan(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Landgoud",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Tarwebloem", 25.0, "kg", True, True)],
        )

        apply_extractie_to_levering(levering, extractie)

        levering.refresh_from_db()
        self.assertEqual(levering.leveringsdatum, self.FIXED_NOW.date())

    def test_onleesbare_pakbon_verzet_de_datum_wel(self) -> None:
        """De kop kan leesbaar zijn terwijl de regels dat niet zijn; de datum telt dan ook."""
        levering = Levering.objects.create(tenant=self.tenant)
        extractie = PakbonExtractie(
            leverancier="Landgoud",
            leveringsdatum="2026-04-20",
            leesbaar=False,
            regels=[],
        )

        apply_extractie_to_levering(levering, extractie)

        levering.refresh_from_db()
        self.assertEqual(levering.leveringsdatum, date(2026, 4, 20))


class LeveringenOverzichtTests(MadeFlowTestCase):
    def test_overzicht_query_prefetcht_regels_en_ingredienten(self) -> None:
        supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="Bio bloem")
        for index in range(3):
            levering = Levering.objects.create(tenant=self.tenant, supplier=supplier)
            Leveringsregel.objects.create(
                levering=levering,
                ingredient=ingredient if index == 0 else None,
                ruwe_naam=f"Bloem {index}",
            )

        with self.assertNumQueries(3):
            leveringen = leveringen_voor_overzicht(self.tenant)
            payload = [
                (
                    levering.supplier.name if levering.supplier else None,
                    [
                        regel.ingredient.name if regel.ingredient else None
                        for regel in levering.regels.all()
                    ],
                )
                for levering in leveringen
            ]

        self.assertEqual(len(payload), 3)

    def test_overzicht_is_tenant_scoped(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere bakker overzicht",
            slug="andere-overzicht",
            domain="andere-overzicht.test",
            domain_verified=True,
        )
        eigen = Levering.objects.create(tenant=self.tenant)
        Levering.objects.create(tenant=other_tenant)

        leveringen = leveringen_voor_overzicht(self.tenant)

        self.assertEqual([item.pk for item in leveringen], [eigen.pk])


class DrieNiveausIntakeTests(MadeFlowTestCase):
    """De bon kent colli x stuks per colli x inhoud, plus bedrag, soort en bontotaal."""

    def _extractie(self, **regel_velden: object) -> PakbonExtractie:
        basis: dict[str, object] = {
            "ruwe_naam": "Haverdrank Barista",
            "hoeveelheid": 10.0,
            "eenheid": "doos",
            "is_organic": True,
            "zeker": True,
            "stuks_per_colli": 6.0,
            "inhoud_per_stuk": 1.0,
            "inhoud_eenheid": "l",
            "prijs": 2.03,
            "prijs_soort": "per_stuk",
            "bedrag": 121.80,
            "regel_soort": "product",
        }
        basis.update(regel_velden)
        return PakbonExtractie(
            leverancier="BD-Totaal",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel(**basis)],  # type: ignore[arg-type]
            totaalbedrag=1235.68,
        )

    def test_velden_landen_op_de_leveringsregel(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._extractie())

        regel = levering.regels.get()
        self.assertEqual(regel.stuks_per_colli, Decimal("6"))
        self.assertEqual(regel.bedrag, Decimal("121.80"))
        self.assertEqual(regel.regel_soort, "product")

    def test_bontotaal_landt_op_de_levering(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._extractie())

        levering.refresh_from_db()
        self.assertEqual(levering.totaalbedrag, Decimal("1235.68"))

    def test_onbekende_regelsoort_valt_terug_op_product(self) -> None:
        # Fail-closed richting "de bakker ziet en controleert het", nooit stil als kosten.
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._extractie(regel_soort="statiegeld"))

        self.assertEqual(levering.regels.get().regel_soort, "product")

    def test_lege_regelsoort_wordt_product(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._extractie(regel_soort=""))

        self.assertEqual(levering.regels.get().regel_soort, "product")

    def test_netto_blijft_leeg_ook_met_stuks_per_colli(self) -> None:
        # Een AI-gok telt nooit als netto; dat blijft de bakker of een geleerde alias.
        levering = Levering.objects.create(tenant=self.tenant)

        apply_extractie_to_levering(levering, self._extractie())

        self.assertIsNone(levering.regels.get().netto_gewicht_g)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ParsePakbonCommandTests(MadeFlowTestCase):
    def _levering_met_foto(self) -> Levering:
        return Levering.objects.create(
            tenant=self.tenant,
            foto=SimpleUploadedFile("p.jpg", b"fake-bytes", content_type="image/jpeg"),
        )

    def test_command_populates_regels(self) -> None:
        levering = self._levering_met_foto()
        extractie = PakbonExtractie(
            leverancier="Meneba",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Bloem", 25.0, "kg", True, True)],
        )
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon", return_value=extractie
        ):
            call_command("parse_pakbon", levering.id)

        self.assertEqual(levering.regels.count(), 1)

    def test_command_laat_een_bevestigde_levering_ongemoeid(self) -> None:
        """Een late worker na bevestigen vervangt de regels van SKAL-bewijs nooit."""
        levering = self._levering_met_foto()
        Leveringsregel.objects.create(levering=levering, ruwe_naam="Bloem", hoeveelheid=250)
        Levering.objects.filter(pk=levering.pk).update(status=LeveringStatus.BEVESTIGD)

        with patch("sourcing.management.commands.parse_pakbon.extract_pakbon") as extract:
            call_command("parse_pakbon", levering.id)

        extract.assert_not_called()
        levering.refresh_from_db()
        self.assertEqual((levering.status, levering.regels.count()), ("bevestigd", 1))

    def test_command_fail_closed_markeert_mislukt(self) -> None:
        """Een leesfout blijft terugvindbaar als mislukte Levering met foto en foutmelding."""
        levering = self._levering_met_foto()
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon",
            side_effect=PakbonExtractError("onleesbaar"),
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.MISLUKT)
        self.assertEqual(levering.leesfout, "onleesbaar")
        self.assertEqual(levering.regels.count(), 0)

    def test_command_controleert_de_bon_na_de_match(self) -> None:
        """Na het lezen staat er meteen een controle-uitkomst; het scherm rekent niet zelf."""
        levering = self._levering_met_foto()
        extractie = PakbonExtractie(
            leverancier="BD-Totaal",
            leveringsdatum=None,
            leesbaar=True,
            regels=[
                PakbonRegel(
                    ruwe_naam="Roomboter",
                    hoeveelheid=2.0,
                    eenheid="doos",
                    is_organic=False,
                    zeker=True,
                    stuks_per_colli=1.0,
                    inhoud_per_stuk=10.0,
                    inhoud_eenheid="kg",
                    prijs=82.88,
                    prijs_soort="per_colli",
                    bedrag=165.76,
                    regel_soort="product",
                )
            ],
            totaalbedrag=165.76,
        )
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon", return_value=extractie
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.controle_status, BonControleStatus.ROND)
        self.assertEqual(levering.controle_groen, 1)
        self.assertEqual(levering.regels.get().controle_status, RegelControleStatus.GROEN)

    def test_command_laat_de_controle_onbekend_bij_een_mislukte_lezing(self) -> None:
        levering = self._levering_met_foto()
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon",
            side_effect=PakbonExtractError("onleesbaar"),
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.controle_status, BonControleStatus.ONBEKEND)
        self.assertEqual(levering.controle_groen, 0)
        self.assertEqual(levering.controle_rood, 0)

    def test_command_bewaart_ruwe_respons_promptversie_en_model(self) -> None:
        """Feedback-lus: wat het model teruggaf, waarmee, en met welke prompt."""
        levering = self._levering_met_foto()
        ruw: dict[str, Any] = {
            "leverancier": "Meneba",
            "leesbaar": True,
            "regels": [{"ruwe_naam": "Bloem"}],
        }
        extractie = PakbonExtractie(
            leverancier="Meneba",
            leveringsdatum=None,
            leesbaar=True,
            regels=[PakbonRegel("Bloem", 25.0, "kg", True, True)],
            ruw=ruw,
        )
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon", return_value=extractie
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.ai_respons, ruw)
        self.assertEqual(levering.prompt_versie, PROMPT_VERSION)
        self.assertEqual(levering.ai_model, MODEL)

    def test_command_bewaart_ruwe_respons_ook_bij_onleesbaar(self) -> None:
        """Een bon die het model niet kon lezen is juist de bon die je wil nakijken."""
        levering = self._levering_met_foto()
        ruw: dict[str, Any] = {"leverancier": None, "leesbaar": False, "regels": []}
        extractie = PakbonExtractie(
            leverancier=None,
            leveringsdatum=None,
            leesbaar=False,
            regels=[],
            ruw=ruw,
        )
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon", return_value=extractie
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.MISLUKT)
        self.assertEqual(levering.ai_respons, ruw)
        self.assertEqual(levering.prompt_versie, PROMPT_VERSION)

    def test_command_zonder_antwoord_laat_de_lezing_velden_leeg(self) -> None:
        """Geen antwoord van het model (API/parse-fout) = niets te bewaren."""
        levering = self._levering_met_foto()
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon",
            side_effect=PakbonExtractError("Claude-call mislukt"),
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertIsNone(levering.ai_respons)
        self.assertEqual(levering.prompt_versie, "")
        self.assertEqual(levering.ai_model, "")

    def test_command_onleesbare_extractie_markeert_mislukt(self) -> None:
        levering = self._levering_met_foto()
        extractie = PakbonExtractie(
            leverancier=None,
            leveringsdatum=None,
            leesbaar=False,
            regels=[],
        )
        with patch(
            "sourcing.management.commands.parse_pakbon.extract_pakbon", return_value=extractie
        ):
            call_command("parse_pakbon", levering.id)

        levering.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.MISLUKT)
        self.assertEqual(levering.leesfout, "Pakbon niet leesbaar.")
