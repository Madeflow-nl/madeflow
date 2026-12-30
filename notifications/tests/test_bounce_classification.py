"""Unit-tests voor classify_bounce (Laag 1, SimpleTestCase, geen DB).

Dekt de zes spec-gevallen uit PLAN_BOUNCE_CLASSIFICATIE.md plus de twee
misbruikscenario's:
- "550" met RBL-tekst MOET als VERZENDER_GEBLOKKEERD eindigen, niet als
  ADRES_ONGELDIG (sender-block-check gaat voor de code-mapping).
- Lege/onbekende melding mag de klant NOOIT flaggen.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from notifications.bounce_classification import (
    BounceCategory,
    BounceOwner,
    classify_bounce,
)


class ClassifyBounceTests(SimpleTestCase):
    def test_550_mailbox_does_not_exist_is_adres_ongeldig(self) -> None:
        result = classify_bounce("550", "mailbox does not exist", "permanent")
        self.assertEqual(result.category, BounceCategory.ADRES_ONGELDIG)
        self.assertEqual(result.owner, BounceOwner.BAKKER)
        self.assertTrue(result.flags_customer)

    def test_550_rbl_spamcop_is_verzender_geblokkeerd(self) -> None:
        # Misbruikscenario: 550 maar de tekst zegt RBL/spamcop. Sender-block
        # gaat voor de code-mapping, dus klant wordt NIET geflagd.
        result = classify_bounce(
            "550",
            "your IP 1.2.3.4 is in RBL ... spamcop ...",
            "permanent",
        )
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertEqual(result.owner, BounceOwner.MADEFLOW)
        self.assertFalse(result.flags_customer)

    def test_552_mailbox_full_is_tijdelijk(self) -> None:
        result = classify_bounce("552", "mailbox full", "permanent")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)
        self.assertFalse(result.flags_customer)

    def test_450_greylisted_temporary_is_tijdelijk(self) -> None:
        # "greylisted" bevat letterlijk "listed", maar mag de sender-block
        # check niet triggeren dankzij woordgrens-matching.
        result = classify_bounce("450", "greylisted, try again", "temporary")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)
        self.assertFalse(result.flags_customer)

    def test_554_blocked_due_to_spamhaus_is_verzender_geblokkeerd(self) -> None:
        result = classify_bounce("554", "message blocked due to spamhaus", "permanent")
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertFalse(result.flags_customer)

    def test_empty_input_is_onbekend_no_flag(self) -> None:
        # Misbruikscenario: ONBEKEND mag de klant nooit flaggen.
        result = classify_bounce("", "", "permanent")
        self.assertEqual(result.category, BounceCategory.ONBEKEND)
        self.assertFalse(result.flags_customer)

    def test_reden_teksten_zijn_nl(self) -> None:
        # Sanity-check: alle categorieen leveren een niet-lege Nederlandse
        # reden zodat de webhook (COMMIT_2) en digest (Laag 3) er direct op
        # kunnen leunen.
        cases = [
            classify_bounce("550", "mailbox does not exist", "permanent"),
            classify_bounce("554", "spamhaus", "permanent"),
            classify_bounce("450", "greylisted", "temporary"),
            classify_bounce("", "", "permanent"),
        ]
        for r in cases:
            self.assertTrue(r.reason)
            self.assertNotIn("Mailbox bestaat niet", r.reason)  # geen oude tekst


class ClassifyBouncePostmarkTypeTests(SimpleTestCase):
    """Structured-first op Postmark's `Type` (in error_code), C8.

    De Description-tekst is hier bewust leeg/misleidend om te bewijzen dat de
    gestructureerde Type wint van keyword-matching.
    """

    def test_hardbounce_is_adres_ongeldig_en_flagt_klant(self) -> None:
        result = classify_bounce("HardBounce", "", "permanent")
        self.assertEqual(result.category, BounceCategory.ADRES_ONGELDIG)
        self.assertEqual(result.owner, BounceOwner.BAKKER)
        self.assertTrue(result.flags_customer)

    def test_bad_email_address_is_adres_ongeldig(self) -> None:
        result = classify_bounce("BadEmailAddress", "", "permanent")
        self.assertEqual(result.category, BounceCategory.ADRES_ONGELDIG)
        self.assertTrue(result.flags_customer)

    def test_blocked_is_verzender_geblokkeerd_zonder_flag(self) -> None:
        # Misbruikscenario: een RBL/Blocked mag de klant NOOIT flaggen.
        result = classify_bounce("Blocked", "", "permanent")
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertEqual(result.owner, BounceOwner.MADEFLOW)
        self.assertFalse(result.flags_customer)

    def test_dmarc_policy_is_verzender_geblokkeerd_zonder_flag(self) -> None:
        result = classify_bounce("DMARCPolicy", "", "permanent")
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertFalse(result.flags_customer)

    def test_softbounce_is_tijdelijk(self) -> None:
        result = classify_bounce("SoftBounce", "", "permanent")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)
        self.assertFalse(result.flags_customer)

    def test_transient_is_tijdelijk(self) -> None:
        result = classify_bounce("Transient", "", "permanent")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)

    def test_dns_error_is_tijdelijk(self) -> None:
        result = classify_bounce("DnsError", "", "permanent")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)

    def test_structured_type_wint_van_misleidende_keyword(self) -> None:
        # Type=Blocked maar de tekst zegt "does not exist": Type wint -> niet flaggen.
        result = classify_bounce("Blocked", "mailbox does not exist", "permanent")
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertFalse(result.flags_customer)

    def test_onbekend_type_valt_terug_op_fallback_zonder_flag(self) -> None:
        # Onbekend Postmark-Type zonder keyword -> ONBEKEND, klant NIET flaggen.
        result = classify_bounce("ManuallyDeactivated", "", "permanent")
        self.assertEqual(result.category, BounceCategory.ONBEKEND)
        self.assertFalse(result.flags_customer)

    def test_onbekend_type_met_temporary_severity_blijft_tijdelijk(self) -> None:
        # Niet-gemapt Type maar severity=temporary -> fallback-regel TIJDELIJK.
        result = classify_bounce("Unknown", "", "temporary")
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)


class SenderBlockGaatVoorDeTypeMappingTests(SimpleTestCase):
    """De ruwe SMTP-respons wint van Postmark's gestructureerde bounce-type.

    Aanleiding: KRS-2026-1370, 27 aug 2026. Postmark meldde `SoftBounce` met de
    boilerplate "mailbox full, account disabled, exceeds quota, out of disk
    space", terwijl natuurwinkel.example in werkelijkheid onze verzendende IP weigerde
    omdat die op de SpamCop-blacklist stond. De oude volgorde mapte het blind op
    TIJDELIJK, met als gevolg: verkeerde eigenaar (bakker in plaats van
    MadeFlow), geen auto-retry, en een melding die beloofde dat het systeem het
    opnieuw zou proberen terwijl er niets gebeurde.
    """

    SPAMCOP = (
        "smtp; 554 5.7.1 Service unavailable; Client host [198.51.100.215] "
        "blocked using bl.spamcop.net; Blocked - see https://www.spamcop.net/bl.shtml"
    )
    SOFT_BOILERPLATE = (
        "Unable to temporarily deliver message (i.e. mailbox full, account "
        "disabled, exceeds quota, out of disk space)."
    )

    def test_softbounce_met_spamcop_in_de_smtp_respons_is_verzender_geblokkeerd(self) -> None:
        result = classify_bounce("SoftBounce", self.SOFT_BOILERPLATE, "temporary", self.SPAMCOP)
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertEqual(result.owner, BounceOwner.MADEFLOW)
        self.assertFalse(result.flags_customer)

    def test_softbounce_zonder_blokkade_blijft_gewoon_tijdelijk(self) -> None:
        result = classify_bounce(
            "SoftBounce",
            self.SOFT_BOILERPLATE,
            "temporary",
            "smtp; 452 4.2.2 The email account that you tried to reach is over quota",
        )
        self.assertEqual(result.category, BounceCategory.TIJDELIJK)

    def test_hardbounce_met_blokkade_flagt_de_klant_niet(self) -> None:
        # Outlook bant soms een verzendend IP met een 5xx. Zonder deze volgorde
        # zou de klant op email_invalid komen en helemaal geen post meer krijgen,
        # terwijl zijn adres niets mankeert.
        result = classify_bounce(
            "HardBounce",
            "The server was unable to deliver your message.",
            "permanent",
            "smtp; 550 5.7.606 Access denied, banned sending IP [198.51.100.215]",
        )
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertFalse(result.flags_customer)

    def test_hardbounce_op_een_onbestaand_adres_blijft_de_klant_flaggen(self) -> None:
        result = classify_bounce(
            "HardBounce",
            "The server was unable to deliver your message.",
            "permanent",
            "smtp; 550 5.1.1 <niemand@example.com>: Recipient address rejected: User unknown",
        )
        self.assertEqual(result.category, BounceCategory.ADRES_ONGELDIG)
        self.assertTrue(result.flags_customer)

    def test_zonder_smtp_respons_blijft_het_mailgun_gedrag_gelijk(self) -> None:
        # Het Mailgun-pad kende geen aparte details-tekst; de reden stond in de
        # melding zelf. Die route mag niet veranderen.
        result = classify_bounce("550", "Your IP 198.51.100.237 is in RBL", "permanent")
        self.assertEqual(result.category, BounceCategory.VERZENDER_GEBLOKKEERD)
