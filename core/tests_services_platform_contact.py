"""Tests voor core.services.platform_contact: leeg = geen kanaal, nooit een vast adres."""

from __future__ import annotations

from django.test import SimpleTestCase, override_settings

from core.services.platform_contact import platform_contact, platform_sender

_LEEG = {
    "PLATFORM_SUPPORT_EMAIL": "",
    "PLATFORM_SUPPORT_PHONE": "",
    "PLATFORM_SUPPORT_PHONE_DISPLAY": "",
    "PLATFORM_CONTACT_NAME": "",
    "PLATFORM_CONTACT_PHOTO_URL": "",
    "PLATFORM_FROM_NAME": "",
    "PLATFORM_FROM_EMAIL": "",
}


@override_settings(**_LEEG)
class PlatformContactTests(SimpleTestCase):
    def test_leeg_geeft_lege_velden(self) -> None:
        contact = platform_contact()
        self.assertEqual(
            (contact.support_email, contact.phone, contact.name, contact.photo_url),
            ("", "", "", ""),
        )
        self.assertEqual(contact.phone_display, "")
        self.assertEqual(contact.whatsapp, "")

    @override_settings(PLATFORM_SUPPORT_PHONE=" +31 6 12345678 ")
    def test_whatsapp_alleen_cijfers_en_display_valt_terug_op_nummer(self) -> None:
        contact = platform_contact()
        self.assertEqual(contact.whatsapp, "31612345678")
        self.assertEqual(contact.phone_display, "+31 6 12345678")

    @override_settings(PLATFORM_SUPPORT_PHONE="+31612345678", PLATFORM_SUPPORT_PHONE_DISPLAY="06 1")
    def test_display_wint_als_ingesteld(self) -> None:
        self.assertEqual(platform_contact().phone_display, "06 1")


@override_settings(**_LEEG)
class PlatformSenderTests(SimpleTestCase):
    def test_zonder_adres_default_afzender(self) -> None:
        self.assertEqual(platform_sender(), (None, None))

    @override_settings(PLATFORM_FROM_NAME="Sam", PLATFORM_FROM_EMAIL="")
    def test_naam_zonder_adres_telt_niet(self) -> None:
        self.assertEqual(platform_sender(), (None, None))

    @override_settings(PLATFORM_FROM_EMAIL="sam@example.com")
    def test_adres_zonder_naam(self) -> None:
        self.assertEqual(platform_sender(), ("sam@example.com", "sam@example.com"))

    @override_settings(PLATFORM_FROM_NAME='Sam "de bakker"', PLATFORM_FROM_EMAIL="sam@example.com")
    def test_naam_wordt_veilig_gequote(self) -> None:
        afzender, antwoord = platform_sender()
        self.assertEqual(afzender, '"Sam \\"de bakker\\"" <sam@example.com>')
        self.assertEqual(antwoord, "sam@example.com")
