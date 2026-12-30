"""Melding na opslaan van een vaste bestelling: datum en reden in de taal van de klant (61T010).

Fixtures uit `tests_api_extra_lines`: FIXED_NOW woensdag 6 mei 2026 12:00, klaarstaande
bestelling voor vrijdag 8 mei. Het Nederlands blijft woordelijk gelijk (zie
`tests_services_wijzig_levering` en `tests_services_wijzig_koude_blik`).
"""

from __future__ import annotations

import json
from datetime import date

from django.test import override_settings
from django.utils import translation

from orders.models import PickupLocation
from recurring_orders import tests_api_extra_lines as api_tests
from recurring_orders.services.klaarstaande_wijzig import _punt_kan_niet


@override_settings(ALLOWED_HOSTS=["*"])
class KlaarstaandeMeldingTaalTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    DOMEIN = "testbakkerij.nl"

    def _klant_in(self, taal: str) -> None:
        # De browser roept de API aan op de winkelhost; daar geldt de taal van de klant.
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.domain = self.DOMEIN
        self.tenant.save(update_fields=["language_pack", "domain"])
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])

    def test_api_geeft_de_datum_in_de_taal_van_de_klant(self) -> None:
        self._klant_in("en")
        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])
        response = self.klant_client.post(
            f"{api_tests.ENDPOINT}{self.schedule.id}/wijzig/",
            data=json.dumps({"lines": [{"product_id": self.croissant.id, "quantity": 3}]}),
            content_type="application/json",
            HTTP_HOST=self.DOMEIN,
        )
        self.assertEqual(response.status_code, 200, response.content)
        klaar = response.json()["klaarstaande"]
        self.assertFalse(klaar["toegepast"])
        self.assertEqual(klaar["datum_tekst"], "Friday 8 May")

    def test_reden_hele_zin_en_locatienaam_letterlijk(self) -> None:
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel %(datum)s $&", address="Markt 1"
        )
        dag = date(2026, 5, 8)
        verwacht = {
            "nl": "Winkel %(datum)s $& is op vrijdag 08 mei dicht of vol",
            "en": "Winkel %(datum)s $& is closed or full on Friday 8 May",
            "de": "Winkel %(datum)s $& ist am Freitag, 8. Mai geschlossen oder voll",
            "fr": "Winkel %(datum)s $& est fermé ou complet le vendredi 8 mai",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(_punt_kan_niet(winkel, dag), tekst)
