"""TOTP-geheimen versleuteld in de database (security-punt 8, 15 dec 2026).

``django_otp`` bewaart ``TOTPDevice.key`` als kale hex in een CharField(80). We wisselen
dat veld bij het opstarten om voor ``EncryptedCharField`` (Fernet, ``FIELD_ENCRYPTION_KEY``):
in Python blijft ``device.key`` de platte hex (``bin_key`` en de codecontrole werken
ongewijzigd), in de database staat ``enc::<token>``. De kolom is breder gemaakt in
``accounts/otp_totp_migraties`` (``MIGRATION_MODULES``), dat de migraties van django-otp
vervangt: bij een update van django-otp daar de nieuwe migraties naast leggen.

Beschermt dumps en back-ups, niet een inbraak in de app zelf (de sleutel staat in dezelfde env).
"""

from __future__ import annotations

from core.model_fields import EncryptedCharField

OTP_SLEUTEL_MAX_LENGTH = 255


def versleutel_totp_sleutel() -> None:
    from django_otp.plugins.otp_totp.models import TOTPDevice

    veld = TOTPDevice._meta.get_field("key")
    if isinstance(veld, EncryptedCharField):
        return
    veld.__class__ = EncryptedCharField
    veld.max_length = OTP_SLEUTEL_MAX_LENGTH
    # De MaxLengthValidator(80) van CharField blijft staan: hij toetst de platte hex, niet het token.
