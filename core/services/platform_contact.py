"""Platformcontact: wie er achter deze installatie zit (supportkanalen, eigenaarsmail).

Alles komt uit settings (env/secrets) en is standaard leeg. Een leeg veld betekent dat
het bijbehorende kanaal of blok verdwijnt; de code valt nooit terug op een vast adres
of nummer. Zie `.env.example`, blok "Platformcontact".
"""

from __future__ import annotations

from dataclasses import dataclass
from email.utils import formataddr

from django.conf import settings


@dataclass(frozen=True)
class PlatformContact:
    support_email: str
    phone: str
    phone_display: str
    name: str
    photo_url: str
    postal_address: str

    @property
    def whatsapp(self) -> str:
        """Nummer in wa.me-formaat: alleen cijfers, landcode zonder +."""
        return "".join(ch for ch in self.phone if ch.isdigit())


def platform_contact() -> PlatformContact:
    """Lees het platformcontact uit settings; ontbrekende waarden worden ''."""
    phone = (getattr(settings, "PLATFORM_SUPPORT_PHONE", "") or "").strip()
    display = (getattr(settings, "PLATFORM_SUPPORT_PHONE_DISPLAY", "") or "").strip()
    return PlatformContact(
        support_email=(getattr(settings, "PLATFORM_SUPPORT_EMAIL", "") or "").strip(),
        phone=phone,
        phone_display=display or phone,
        name=(getattr(settings, "PLATFORM_CONTACT_NAME", "") or "").strip(),
        photo_url=(getattr(settings, "PLATFORM_CONTACT_PHOTO_URL", "") or "").strip(),
        postal_address=(getattr(settings, "PLATFORM_POSTAL_ADDRESS", "") or "").strip(),
    )


def platform_sender() -> tuple[str | None, str | None]:
    """Afzender en antwoordadres voor de eigenaarsmail.

    Returnt ``(None, None)`` zonder ``PLATFORM_FROM_EMAIL``: ``send_email`` gebruikt dan
    ``DEFAULT_FROM_EMAIL``. De eigenaar krijgt zijn wachtwoordlink dus altijd.
    """
    email = (getattr(settings, "PLATFORM_FROM_EMAIL", "") or "").strip()
    if not email:
        return None, None
    name = (getattr(settings, "PLATFORM_FROM_NAME", "") or "").strip()
    return (formataddr((name, email)) if name else email), email
