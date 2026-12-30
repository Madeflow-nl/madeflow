"""TOTP-geheimen staan versleuteld in de database (security-punt 8, 15 dec 2026)."""

from __future__ import annotations

import importlib
import re

from django.apps import apps
from django.db import connection
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.totp import (
    confirm_enrollment,
    get_or_create_enrollment_device,
    verify_login_code,
)
from core.test_base import MadeFlowTestCase

HEX40 = re.compile(r"^[0-9a-f]{40}$")


def _kolom(pk: int) -> str:
    with connection.cursor() as cur:
        cur.execute("SELECT key FROM otp_totp_totpdevice WHERE id = %s", [pk])
        return str(cur.fetchone()[0])


def _zet_plat(pk: int, hex_: str) -> None:
    with connection.cursor() as cur:
        cur.execute("UPDATE otp_totp_totpdevice SET key = %s WHERE id = %s", [hex_, pk])


def _code(device: TOTPDevice) -> str:
    return str(totp(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)).zfill(
        device.digits
    )


class TotpSleutelVersleuteldTests(MadeFlowTestCase):
    def test_database_bevat_geen_platte_hex(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        kolom = _kolom(device.pk)
        self.assertTrue(kolom.startswith("enc::"))
        self.assertNotIn(device.key, kolom)
        self.assertFalse(HEX40.match(kolom))

    def test_python_geeft_platte_hex_en_code_klopt(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        opnieuw = TOTPDevice.objects.get(pk=device.pk)
        self.assertRegex(opnieuw.key, HEX40)
        self.assertTrue(opnieuw.verify_token(_code(opnieuw)))
        self.assertFalse(opnieuw.verify_token("000000" if _code(opnieuw) != "000000" else "111111"))

    def test_opslaan_van_ander_veld_laat_sleutel_gelijk(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        hex_ = device.key
        geladen = TOTPDevice.objects.get(pk=device.pk)
        geladen.name = "andere naam"
        geladen.save()
        self.assertEqual(TOTPDevice.objects.get(pk=device.pk).key, hex_)
        self.assertTrue(_kolom(device.pk).startswith("enc::"))

    def test_migratie_versleutelt_bestaande_platte_sleutel_en_terug(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        hex_ = "ab" * 20
        _zet_plat(device.pk, hex_)
        # Een nog-platte rij blijft leesbaar (vóór de migratie).
        self.assertEqual(TOTPDevice.objects.get(pk=device.pk).key, hex_)
        migratie = importlib.import_module("accounts.otp_totp_migraties.0005_key_versleutelen")
        migratie.versleutel(apps, None)
        self.assertTrue(_kolom(device.pk).startswith("enc::"))
        self.assertNotIn(hex_, _kolom(device.pk))
        self.assertEqual(TOTPDevice.objects.get(pk=device.pk).key, hex_)

    def test_maximale_sleutel_van_40_bytes_past_in_de_kolom(self) -> None:
        device = TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)
        device.key = "f" * 80
        device.save()
        self.assertLessEqual(len(_kolom(device.pk)), 255)
        self.assertEqual(TOTPDevice.objects.get(pk=device.pk).key, "f" * 80)

    def test_koppelen_en_inloggen_met_code_via_de_services(self) -> None:
        device = get_or_create_enrollment_device(self.user)
        self.assertTrue(_kolom(device.pk).startswith("enc::"))
        self.assertIsNotNone(confirm_enrollment(self.user, _code(device)))
        volgende = TOTPDevice.objects.get(
            pk=device.pk
        )  # een code later: dezelfde code mag niet twee keer
        code = str(
            totp(volgende.bin_key, step=volgende.step, t0=volgende.t0, digits=6, drift=1)
        ).zfill(6)
        self.assertIsNotNone(verify_login_code(self.user, code))
        self.assertIsNone(verify_login_code(self.user, "abcdef"))
