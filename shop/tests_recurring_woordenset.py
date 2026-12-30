"""Mijn herhalingen spreekt de woordenset (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_02).

Woordenset in `docs/features/herhaalde-bestellingen.md`: "je vaste bestelling" voor de
afspraak, "je bestelling van {dag datum}" voor één keer; geen "run" of "afspraak".
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from django.conf import settings
from django.test import override_settings

from shop.tests_recurring_levering_card import PAGINA, _LeveringKaartBase

_JS = Path(settings.BASE_DIR) / "static" / "js" / "webshop"


@override_settings(ROOT_URLCONF="shop.urls")
class WoordensetPaginaTests(_LeveringKaartBase):
    def _html(self) -> str:
        return " ".join(self.klant_client.get(PAGINA).content.decode().split())

    def test_intro_zonder_run_of_afspraak(self) -> None:
        html = self._html()
        self.assertIn("Hier staan je vaste bestellingen. Je hoeft niets te doen:", html)
        self.assertNotIn("elke run", html)
        self.assertNotIn("vaste afspraken", html)

    def test_geen_op_basis_van_bestelling(self) -> None:
        self.assertNotIn("Op basis van bestelling", self._html())

    def test_vaste_dag_vanaf_in_plaats_van_startdatum(self) -> None:
        html = self._html()
        self.assertIn("Vaste dag vanaf", html)
        self.assertNotIn(">Startdatum<", html)

    def test_wacht_stand(self) -> None:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        html = self._html()
        self.assertIn("Je vaste bestelling wacht nog op jouw bevestiging.", html)
        self.assertNotIn("staat klaar, maar loopt nog niet", html)

    def test_intrekken_via_de_bevestigingsmodal(self) -> None:
        html = self._html()
        self.assertIn('@rec-intrekken="openStop($event.detail, true)"', html)
        self.assertIn("Aanvraag intrekken?", html)

    def test_klaarstaand_zegt_je_bestelling_van(self) -> None:
        order = self._klaar(date(2026, 5, 8))
        html = self._html()
        self.assertIn(f"Je bestelling van vrijdag 08 mei staat klaar ({order.order_number}).", html)

    def test_pauze_spreekt_van_levering(self) -> None:
        html = self._html()
        self.assertIn("Je volgende levering is weer op", html)
        self.assertNotIn("Je volgende afhaal", html)


class WoordensetScriptTests(_LeveringKaartBase):
    """De melding na opslaan en de foutteksten staan als hele zinnen in de JS."""

    def test_melding_na_opslaan_zegt_wat_er_geraakt_is(self) -> None:
        js = (_JS / "recurring_edit.js").read_text(encoding="utf-8")
        # Hele zinnen met benoemde placeholders sinds 61T010 (meertaligheid).
        self.assertIn("'Opgeslagen. Ook je bestelling van %(dag)s is aangepast.'", js)
        self.assertIn(
            "'Opgeslagen. Je bestelling van %(dag)s blijft zoals hij was (%(reden)s). "
            "Dit geldt vanaf %(vanaf)s.'",
            js,
        )
        self.assertNotIn("'Kies een geldige startdatum'", js)

    def test_backoffice_houdt_confirm_stop(self) -> None:
        # De backoffice (overzicht, paneel, klantkaart) roept confirmStop aan; Mijn
        # herhalingen niet meer (koude blik 4 okt, bevinding A).
        js = (_JS / "recurring.js").read_text(encoding="utf-8")
        self.assertIn("confirmStop: function (scheduleId)", js)


@override_settings(ROOT_URLCONF="shop.urls")
class WoordensetGeenConfirmTests(_LeveringKaartBase):
    def test_mijn_herhalingen_roept_geen_window_confirm_aan(self) -> None:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        html = self.klant_client.get(PAGINA).content.decode()
        self.assertNotIn("confirmStop", html)
