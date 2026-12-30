"""Kaart "Mails bij verzenden" op de bestelproces-tab: tonen, opslaan, fout, voorbeeld."""

from __future__ import annotations

from django.urls import reverse

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from notifications.models import Verzendmails

URL = reverse("core:settings_tab", kwargs={"tab": "bestelproces"})
BASIS = {"order_cutoff_days": "1", "extra_telt_in_limiet": "on", "vm-kaart": "1"}


class VerzendmailsKaartTests(MadeFlowTestCase):
    def test_get_toont_kaart_met_voorbeeld(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, "Mails bij verzenden")
        self.assertContains(response, 'name="vm-ingepakt_tekst"')
        self.assertContains(response, 'enctype="multipart/form-data"')
        # Zonder post-bestelling: voorbeeld met vaste waarden en onze standaardtekst.
        self.assertContains(response, "Lotte, je bestelling zit in de doos")

    def test_opslaan_bewaart_en_logt(self) -> None:
        self.client.post(
            URL, {**BASIS, "vm-ondertekening": "Marit en het team", "vm-ingepakt_aan": "on"}
        )
        instelling = Verzendmails.objects.for_tenant(self.tenant).get()
        self.assertEqual(instelling.ondertekening, "Marit en het team")
        self.assertTrue(instelling.ingepakt_aan)
        self.assertTrue(ActivityLog.objects.filter(target_type="verzendmails").exists())

    def test_ingepakt_mail_uitzetten(self) -> None:
        self.client.post(URL, BASIS)
        self.assertFalse(Verzendmails.objects.for_tenant(self.tenant).get().ingepakt_aan)

    def test_fout_invulveld_slaat_kaart_niet_op_maar_rest_wel(self) -> None:
        response = self.client.post(
            URL,
            {**BASIS, "vm-ingepakt_tekst": "Hoi {klant}", "order_cutoff_days": "3"},
            follow=True,
        )
        self.assertContains(response, "{klant} kennen we niet")
        self.assertContains(response, "Hoi {klant}")  # getypte tekst blijft staan
        self.assertContains(response, 'id="vm-ingepakt_tekst-fout"')
        self.assertFalse(Verzendmails.objects.for_tenant(self.tenant).exists())
        # Eén keer: daarna weer de opgeslagen (lege) stand.
        self.assertNotContains(self.client.get(URL), "Hoi {klant}")
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_cutoff_days, 3)

    def test_zonder_kaart_niets_aangemaakt(self) -> None:
        self.client.post(URL, {"order_cutoff_days": "1"})
        self.assertFalse(Verzendmails.objects.exists())
