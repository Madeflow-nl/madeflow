"""Tests voor parse_recipient_snapshot (pure helper, geen Django nodig)."""

from __future__ import annotations

from unittest import TestCase

from orders.services.providers._recipient import parse_recipient_snapshot
from orders.tests_provider_fixtures import make_recipient_snapshot


class ParseRecipientSnapshotTests(TestCase):
    def test_company_only(self) -> None:
        """Alleen company gevuld: company_name set, firstname leeg + lastname '-'."""
        snap = make_recipient_snapshot(person="", company="Herberg De Wilg")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["company_name"], "Herberg De Wilg")
        self.assertEqual(parsed["firstname"], "")
        self.assertEqual(parsed["lastname"], "-")
        self.assertEqual(parsed["name"], "Herberg De Wilg")

    def test_person_multi_word(self) -> None:
        """Person met spatie(s): rsplit op laatste spatie."""
        snap = make_recipient_snapshot(person="Jan de Vries")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["firstname"], "Jan de")
        self.assertEqual(parsed["lastname"], "Vries")
        self.assertEqual(parsed["name"], "Jan de Vries")

    def test_person_single_word(self) -> None:
        """Person zonder spatie: firstname=person, lastname='-' (Moneybird-minimaal)."""
        snap = make_recipient_snapshot(person="Jan")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["firstname"], "Jan")
        self.assertEqual(parsed["lastname"], "-")
        self.assertEqual(parsed["name"], "Jan")

    def test_no_person_no_company_email_fallback(self) -> None:
        """Geen person, geen company: firstname=email-localpart, lastname='-'."""
        snap = make_recipient_snapshot(person="", company="", email="info@bakker.nl")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["firstname"], "info")
        self.assertEqual(parsed["lastname"], "-")
        self.assertEqual(parsed["name"], "info")

    def test_address_nl_regex_match(self) -> None:
        """address_lines[1]='1234AB Amsterdam' -> zipcode+city split."""
        snap = make_recipient_snapshot(address1="Bakstraat 1", postcode_city="1234AB Amsterdam")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["address1"], "Bakstraat 1")
        self.assertEqual(parsed["zipcode"], "1234AB")
        self.assertEqual(parsed["city"], "Amsterdam")

    def test_address_non_nl_falls_back_to_city(self) -> None:
        """Buitenlands adres: hele regel naar city, zipcode leeg, geen crash."""
        snap = make_recipient_snapshot(address1="Friedrichstr. 100", postcode_city="10115 Berlin")
        parsed = parse_recipient_snapshot(dict(snap))
        self.assertEqual(parsed["address1"], "Friedrichstr. 100")
        self.assertEqual(parsed["zipcode"], "")
        self.assertEqual(parsed["city"], "10115 Berlin")

    def test_address_lines_empty(self) -> None:
        """Geen address_lines: alle adres-velden leeg, geen crash."""
        parsed = parse_recipient_snapshot({"email": "x@y.nl", "address_lines": []})
        self.assertEqual(parsed["address1"], "")
        self.assertEqual(parsed["zipcode"], "")
        self.assertEqual(parsed["city"], "")

    def test_name_selection_for_exact_style(self) -> None:
        """name = person OR company OR email-localpart (single Name-field providers)."""
        # Met person: name=person
        parsed = parse_recipient_snapshot(
            dict(make_recipient_snapshot(person="Anna", company="Co"))
        )
        self.assertEqual(parsed["name"], "Anna")

        # Zonder person, met company: name=company
        parsed = parse_recipient_snapshot(dict(make_recipient_snapshot(person="", company="Co")))
        self.assertEqual(parsed["name"], "Co")

        # Zonder person, zonder company: name=email-localpart
        parsed = parse_recipient_snapshot(
            dict(make_recipient_snapshot(person="", company="", email="info@bakker.nl"))
        )
        self.assertEqual(parsed["name"], "info")

    def test_empty_snapshot_does_not_crash(self) -> None:
        """Misbruikscenario: lege snapshot levert defaults, geen exception."""
        parsed = parse_recipient_snapshot({})
        self.assertEqual(parsed["email"], "")
        self.assertEqual(parsed["company_name"], "")
        self.assertEqual(parsed["firstname"], "")
        self.assertEqual(parsed["lastname"], "-")
        self.assertEqual(parsed["country"], "NL")
