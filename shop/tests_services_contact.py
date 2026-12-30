"""Tests voor het contactformulier: opslaan, mailen en spam tegenhouden.

Het record is leidend. Een bericht mag niet verdwijnen in een mailprobleem, en
een bezoeker mag niet denken dat er niets is aangekomen terwijl dat wel zo is.
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from shop.models import ContactBericht
from shop.services.contact import opslaan_en_mailen


class OpslaanEnMailenTest(MadeFlowTestCase):
    """De service: eerst bewaren, dan pas mailen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@voorbeeld.nl"
        self.tenant.save()

    def test_bericht_wordt_bewaard(self) -> None:
        with patch("shop.services.contact.send_email", return_value=True):
            bericht = opslaan_en_mailen(
                tenant=self.tenant, naam="Marieke", email="m@voorbeeld.nl", bericht="Hallo"
            )

        self.assertEqual(ContactBericht.objects.get(pk=bericht.pk).naam, "Marieke")

    def test_de_mail_gaat_naar_de_bakker_met_de_afzender_als_reply_to(self) -> None:
        with patch("shop.services.contact.send_email", return_value=True) as mock_mail:
            opslaan_en_mailen(
                tenant=self.tenant, naam="Marieke", email="m@voorbeeld.nl", bericht="Hallo"
            )

        argumenten = mock_mail.call_args.kwargs
        self.assertEqual(argumenten["recipient_email"], "bakker@voorbeeld.nl")
        self.assertEqual(argumenten["reply_to"], "m@voorbeeld.nl")
        self.assertEqual(argumenten["tenant"], self.tenant)

    def test_een_mislukte_mail_laat_het_bericht_staan(self) -> None:
        """Anders verdwijnt een klantvraag in een mailprobleem."""
        with patch("shop.services.contact.send_email", return_value=False):
            bericht = opslaan_en_mailen(
                tenant=self.tenant, naam="Marieke", email="m@voorbeeld.nl", bericht="Hallo"
            )

        self.assertTrue(ContactBericht.objects.filter(pk=bericht.pk).exists())

    @override_settings(BAKERY_NOTIFICATION_EMAIL="")
    def test_zonder_adres_wordt_er_niet_gemaild_maar_wel_bewaard(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save()

        with patch("shop.services.contact.send_email") as mock_mail:
            bericht = opslaan_en_mailen(
                tenant=self.tenant, naam="Marieke", email="m@voorbeeld.nl", bericht="Hallo"
            )

        mock_mail.assert_not_called()
        self.assertTrue(ContactBericht.objects.filter(pk=bericht.pk).exists())

    def test_het_bericht_hoort_bij_de_eigen_bakkerij(self) -> None:
        with patch("shop.services.contact.send_email", return_value=True):
            bericht = opslaan_en_mailen(
                tenant=self.tenant, naam="Marieke", email="m@voorbeeld.nl", bericht="Hallo"
            )

        self.assertEqual(bericht.tenant_id, self.tenant.pk)
