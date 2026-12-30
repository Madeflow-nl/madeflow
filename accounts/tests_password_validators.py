"""Tests voor DutchMinimumLengthValidator (COMMIT_4).

Borgt dat de "wachtwoord te kort"-melding Nederlands is (Django 5.2's
gebundelde nl-vertaling mist de %d-variant van die msgid) en dat de
validatie-logica ongewijzigd blijft.
"""

from __future__ import annotations

import hashlib
from unittest.mock import patch

import requests
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from accounts.password_validators import DutchMinimumLengthValidator, PwnedPasswordValidator


class DutchMinimumLengthValidatorTests(SimpleTestCase):
    """De subclass levert NL fout- en help-tekst."""

    def test_error_message_is_dutch(self) -> None:
        validator = DutchMinimumLengthValidator(min_length=12)
        with self.assertRaises(ValidationError) as ctx:
            validator.validate("Xy7q")
        message = " ".join(ctx.exception.messages)
        self.assertIn("te kort", message)
        self.assertIn("12 tekens", message)
        self.assertNotIn("too short", message)

    def test_help_text_is_dutch(self) -> None:
        validator = DutchMinimumLengthValidator(min_length=12)
        help_text = validator.get_help_text()
        self.assertIn("12 tekens", help_text)
        self.assertNotIn("characters", help_text)

    def test_long_password_passes(self) -> None:
        validator = DutchMinimumLengthValidator(min_length=12)
        # Mag geen ValidationError opwerpen.
        validator.validate("EenRuimVoldoendeLangWachtwoord")


class PasswordValidationDutchMessageTests(SimpleTestCase):
    """Via de geconfigureerde AUTH_PASSWORD_VALIDATORS (settings-wiring)."""

    def test_too_short_password_gives_dutch_message(self) -> None:
        """Een alleen-te-kort wachtwoord geeft de NL min-length-melding."""
        with self.assertRaises(ValidationError) as ctx:
            validate_password("Xy7q")  # 4 tekens: alleen te kort
        joined = " ".join(ctx.exception.messages)
        self.assertIn("te kort", joined)
        self.assertNotIn("too short", joined)


def _hibp_split(password: str) -> tuple[str, str]:
    """Geef (prefix, suffix) van de HIBP-vorm (SHA-1, hex, uppercase) terug."""
    digest = hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest().upper()
    return digest[:5], digest[5:]


def _fake_response(status_code: int, text: str) -> object:
    """Minimale stand-in voor een requests.Response (alleen wat de validator leest)."""

    class _Resp:
        def __init__(self) -> None:
            self.status_code = status_code
            self.text = text

    return _Resp()


@override_settings(PWNED_PASSWORD_CHECK_ENABLED=True)
class PwnedPasswordValidatorTests(SimpleTestCase):
    """HIBP-validator: k-anonymity, fail-open, NL-melding, toggle.

    De check staat in test-settings uit; deze class zet 'm expliciet aan.
    ``requests.get`` wordt altijd gemockt — geen echte netwerk-calls.
    """

    def setUp(self) -> None:
        self.validator = PwnedPasswordValidator()

    @patch("accounts.password_validators.requests.get")
    def test_pwned_password_raises(self, mock_get: object) -> None:
        """Komt de suffix in de HIBP-respons voor -> ValidationError."""
        password = "Hergebruikt-Wachtwoord-123"
        _prefix, suffix = _hibp_split(password)
        body = f"0000000000000000000000000000000000A:3\r\n{suffix}:42\r\nFFFF:1"
        mock_get.return_value = _fake_response(200, body)  # type: ignore[attr-defined]
        with self.assertRaises(ValidationError) as ctx:
            self.validator.validate(password)
        message = " ".join(ctx.exception.messages)
        self.assertIn("datalek", message)
        self.assertNotIn("42", message)  # de COUNT lekt niet naar de gebruiker.

    @patch("accounts.password_validators.requests.get")
    def test_safe_password_passes(self, mock_get: object) -> None:
        """Suffix niet in de respons -> geen fout."""
        password = "Een-Zeer-Uniek-Wachtwoord-9f3a"
        body = "0000000000000000000000000000000000A:3\r\nFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF:1"
        mock_get.return_value = _fake_response(200, body)  # type: ignore[attr-defined]
        self.validator.validate(password)  # mag niets opwerpen

    @patch("accounts.password_validators.requests.get")
    def test_fail_open_on_timeout(self, mock_get: object) -> None:
        """HIBP down (timeout) -> set slaagt (fail-open)."""
        mock_get.side_effect = requests.Timeout("HIBP traag")  # type: ignore[attr-defined]
        self.validator.validate("Een-Wachtwoord-Tijdens-Hibp-Down")  # geen fout

    @patch("accounts.password_validators.requests.get")
    def test_fail_open_on_non_200(self, mock_get: object) -> None:
        """Onverwachte status (503) -> set slaagt (fail-open)."""
        mock_get.return_value = _fake_response(503, "")  # type: ignore[attr-defined]
        self.validator.validate("Een-Wachtwoord-Bij-503")  # geen fout

    @patch("accounts.password_validators.requests.get")
    def test_k_anonymity_only_prefix_leaves(self, mock_get: object) -> None:
        """Alleen de 5-tekens prefix gaat de deur uit, nooit het wachtwoord of de volle hash."""
        password = "Geheim-Wachtwoord-Privacy"
        prefix, suffix = _hibp_split(password)
        mock_get.return_value = _fake_response(200, "FFFF:1")  # type: ignore[attr-defined]
        self.validator.validate(password)
        called_url = mock_get.call_args.args[0]  # type: ignore[attr-defined]
        self.assertTrue(called_url.endswith(f"/range/{prefix}"))
        self.assertNotIn(password, called_url)
        self.assertNotIn(suffix, called_url)

    @patch("accounts.password_validators.requests.get")
    def test_toggle_off_skips_network(self, mock_get: object) -> None:
        """Met de flag uit wordt HIBP niet bevraagd."""
        with override_settings(PWNED_PASSWORD_CHECK_ENABLED=False):
            self.validator.validate("Maakt-Niet-Uit")
        mock_get.assert_not_called()  # type: ignore[attr-defined]

    def test_help_text_is_dutch(self) -> None:
        self.assertIn("datalek", self.validator.get_help_text())
