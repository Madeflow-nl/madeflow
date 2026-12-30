"""Tests voor accounts.services.facturatie_mode (pure stand-helpers + chip).

Deterministisch: expliciete datums, geen live klok. Legt het stand<->veld-
contract vast (gedrag-behoudend) en de chip-tinten incl. de tenant-vlag-
degradatie (Beslist 1: de chip belooft nooit 'automatisch' wat niet gebeurt).
"""

from __future__ import annotations

from datetime import date

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from accounts.services.account_settings import save_account_setting, save_facturatie_mode
from accounts.services.facturatie_mode import (
    FacturatieMode,
    auto_send_blocker,
    build_facturatie_chip,
    derive_mode,
    mode_to_fields,
    validate_facturatie_state,
)
from core.test_base import MadeFlowTestCase

# Deterministisch: altijd-toekomst / altijd-verleden, geen live klok.
_FUTURE = date(2099, 1, 1)
_PAST = date(2000, 1, 1)


def _make_account(test_case: MadeFlowTestCase) -> CustomerAccount:
    """Maak een CustomerAccount voor self.customer (met e-mailadres)."""
    user, _ = User.objects.get_or_create(
        username="fm-test@klant.nl", defaults={"email": "fm-test@klant.nl"}
    )
    test_case.customer.email = "fm-test@klant.nl"
    test_case.customer.save(update_fields=["email"])
    account, _ = CustomerAccount.objects.get_or_create(
        user=user,
        customer=test_case.customer,
        tenant=test_case.tenant,
    )
    return account


class DeriveModeTests(MadeFlowTestCase):
    def test_manual_zonder_auto_is_handmatig(self) -> None:
        self.assertEqual(derive_mode("manual", False), FacturatieMode.HAND)

    def test_frequentie_zonder_auto_is_concept(self) -> None:
        self.assertEqual(derive_mode("biweekly", False), FacturatieMode.CONCEPT)

    def test_auto_aan_is_automatisch(self) -> None:
        self.assertEqual(derive_mode("weekly", True), FacturatieMode.AUTO)

    def test_randstaat_auto_aan_met_manual_blijft_automatisch(self) -> None:
        # auto_send_invoice wint: stand is Automatisch; de modal dwingt later freq af.
        self.assertEqual(derive_mode("manual", True), FacturatieMode.AUTO)


class ModeToFieldsTests(MadeFlowTestCase):
    def test_hand(self) -> None:
        self.assertEqual(mode_to_fields(FacturatieMode.HAND, "weekly"), ("manual", False))

    def test_concept_behoudt_frequentie(self) -> None:
        self.assertEqual(mode_to_fields(FacturatieMode.CONCEPT, "monthly"), ("monthly", False))

    def test_auto_zet_vlag_aan(self) -> None:
        self.assertEqual(mode_to_fields(FacturatieMode.AUTO, "weekly"), ("weekly", True))

    def test_derive_en_mode_to_fields_zijn_invers(self) -> None:
        for freq, auto in [("manual", False), ("biweekly", False), ("weekly", True)]:
            mode = derive_mode(freq, auto)
            self.assertEqual(mode_to_fields(mode, freq), (freq, auto))


class AutoSendBlockerTests(MadeFlowTestCase):
    def test_op_rekening_uit_blokkeert(self) -> None:
        reason = auto_send_blocker(allows_on_account=False, has_email=True)
        self.assertIsNotNone(reason)
        assert reason is not None  # mypy-narrow
        self.assertIn("Op rekening", reason)

    def test_geen_email_blokkeert(self) -> None:
        reason = auto_send_blocker(allows_on_account=True, has_email=False)
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertIn("e-mailadres", reason)

    def test_op_rekening_aan_met_email_mag(self) -> None:
        self.assertIsNone(auto_send_blocker(allows_on_account=True, has_email=True))


class BuildChipTests(MadeFlowTestCase):
    def test_handmatig(self) -> None:
        chip = build_facturatie_chip(
            mode=FacturatieMode.HAND,
            frequency="manual",
            next_invoice_date=None,
            tenant_auto_send_on=True,
        )
        self.assertEqual(chip, {"text": "handmatig", "tone": "neutral"})

    def test_concept_met_datum(self) -> None:
        chip = build_facturatie_chip(
            mode=FacturatieMode.CONCEPT,
            frequency="biweekly",
            next_invoice_date=date(2026, 6, 20),
            tenant_auto_send_on=True,
        )
        self.assertEqual(chip["tone"], "concept")
        self.assertEqual(chip["text"], "concept, tweewekelijks op 20-06-2026")

    def test_concept_zonder_datum_is_nog_niet_ingepland(self) -> None:
        chip = build_facturatie_chip(
            mode=FacturatieMode.CONCEPT,
            frequency="weekly",
            next_invoice_date=None,
            tenant_auto_send_on=True,
        )
        self.assertEqual(chip["tone"], "concept")
        self.assertIn("nog niet ingepland", chip["text"])

    def test_auto_met_tenant_vlag_aan_is_groen(self) -> None:
        chip = build_facturatie_chip(
            mode=FacturatieMode.AUTO,
            frequency="weekly",
            next_invoice_date=date(2026, 6, 20),
            tenant_auto_send_on=True,
        )
        self.assertEqual(chip["tone"], "auto")
        self.assertEqual(chip["text"], "automatisch, wekelijks op 20-06-2026")

    def test_auto_met_tenant_vlag_uit_degradeert_naar_concept(self) -> None:
        # Beslist 1: nooit tint 'auto' zolang de bakkerij-brede vlag uit staat.
        chip = build_facturatie_chip(
            mode=FacturatieMode.AUTO,
            frequency="weekly",
            next_invoice_date=date(2026, 6, 20),
            tenant_auto_send_on=False,
        )
        self.assertEqual(chip["tone"], "concept")
        self.assertNotEqual(chip["tone"], "auto")
        self.assertIn("bakkerij-breed uit", chip["text"])


class ValidateFacturatieStateTests(MadeFlowTestCase):
    def test_hand_stelt_geen_eis(self) -> None:
        # Slaagt zolang er geen ValidationError volgt: HAND negeert frequentie/datum.
        validate_facturatie_state(
            mode=FacturatieMode.HAND,
            frequency="manual",
            next_date=None,
            allows_on_account=False,
            has_email=False,
        )

    def test_concept_zonder_datum_faalt(self) -> None:
        with self.assertRaises(ValidationError):
            validate_facturatie_state(
                mode=FacturatieMode.CONCEPT,
                frequency="weekly",
                next_date=None,
                allows_on_account=True,
                has_email=True,
            )

    def test_concept_verleden_datum_faalt(self) -> None:
        with self.assertRaises(ValidationError):
            validate_facturatie_state(
                mode=FacturatieMode.CONCEPT,
                frequency="weekly",
                next_date=_PAST,
                allows_on_account=True,
                has_email=True,
            )

    def test_auto_zonder_frequentie_faalt(self) -> None:
        with self.assertRaises(ValidationError):
            validate_facturatie_state(
                mode=FacturatieMode.AUTO,
                frequency="manual",
                next_date=_FUTURE,
                allows_on_account=True,
                has_email=True,
            )

    def test_auto_zonder_email_faalt(self) -> None:
        with self.assertRaises(ValidationError):
            validate_facturatie_state(
                mode=FacturatieMode.AUTO,
                frequency="weekly",
                next_date=_FUTURE,
                allows_on_account=True,
                has_email=False,
            )


class SaveFacturatieModeContractTests(MadeFlowTestCase):
    """Stand <-> veld-contract: gedrag-behoudend opslaan per stand."""

    def test_save_hand_zet_manual_en_auto_uit(self) -> None:
        account = _make_account(self)
        account.invoice_frequency = "weekly"
        account.next_invoice_date = _FUTURE
        account.save()

        save_facturatie_mode(account, mode=FacturatieMode.HAND, frequency="manual", next_date=None)

        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "manual")
        self.assertFalse(account.auto_send_invoice)
        self.assertIsNone(account.next_invoice_date)

    def test_save_concept_zet_frequentie_auto_uit(self) -> None:
        account = _make_account(self)
        save_facturatie_mode(
            account, mode=FacturatieMode.CONCEPT, frequency="biweekly", next_date=_FUTURE
        )

        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "biweekly")
        self.assertFalse(account.auto_send_invoice)
        self.assertEqual(account.next_invoice_date, _FUTURE)

    def test_save_auto_zet_frequentie_auto_aan(self) -> None:
        account = _make_account(self)
        account.allows_on_account = True
        account.save()

        save_facturatie_mode(
            account, mode=FacturatieMode.AUTO, frequency="weekly", next_date=_FUTURE
        )

        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "weekly")
        self.assertTrue(account.auto_send_invoice)
        self.assertEqual(account.next_invoice_date, _FUTURE)


class SaveFacturatieModeSideEffectTests(MadeFlowTestCase):
    def test_frequentie_wissel_behoudt_toekomstige_datum(self) -> None:
        """Eén save(): de bewust gekozen toekomstige datum overleeft de freq-wissel."""
        account = _make_account(self)
        account.invoice_frequency = "weekly"
        account.next_invoice_date = _FUTURE
        account.save()

        save_facturatie_mode(
            account, mode=FacturatieMode.CONCEPT, frequency="monthly", next_date=_FUTURE
        )

        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "monthly")
        self.assertEqual(account.next_invoice_date, _FUTURE)


class SaveFacturatieModeGuardTests(MadeFlowTestCase):
    def test_auto_zonder_email_faalt(self) -> None:
        account = _make_account(self)
        account.allows_on_account = True
        account.save()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        with self.assertRaises(ValidationError):
            save_facturatie_mode(
                account, mode=FacturatieMode.AUTO, frequency="weekly", next_date=_FUTURE
            )

    def test_auto_zonder_op_rekening_faalt(self) -> None:
        account = _make_account(self)
        account.allows_on_account = False
        account.save()

        with self.assertRaises(ValidationError):
            save_facturatie_mode(
                account, mode=FacturatieMode.AUTO, frequency="weekly", next_date=_FUTURE
            )

    def test_concept_zonder_datum_faalt(self) -> None:
        account = _make_account(self)
        with self.assertRaises(ValidationError):
            save_facturatie_mode(
                account, mode=FacturatieMode.CONCEPT, frequency="weekly", next_date=None
            )


class FacturatieGuardDrySourceTests(MadeFlowTestCase):
    def test_per_veld_en_combi_geven_zelfde_reden_zonder_email(self) -> None:
        """Bewijs één guard-bron: per-veld én combi geven dezelfde melding."""
        account = _make_account(self)
        account.allows_on_account = True
        account.save()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        with self.assertRaises(ValidationError) as per_veld:
            save_account_setting(account, "auto_send_invoice", True)
        with self.assertRaises(ValidationError) as combi:
            save_facturatie_mode(
                account, mode=FacturatieMode.AUTO, frequency="weekly", next_date=_FUTURE
            )

        self.assertEqual(per_veld.exception.messages, combi.exception.messages)
