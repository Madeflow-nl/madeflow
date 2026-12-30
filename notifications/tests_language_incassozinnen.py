"""Incassozinnen in de klantmails in de mailtaal (juridische batch 76T021, besluit productowner 2026-11-18).

De slotzin van "Je vaste bestelling is bevestigd" en de vooraankondiging in de factuurmail (HTML en
platte tekst). NL woordelijk gelijk; de termijn "2 dagen" verandert niet (besluit 4a).
"""

from __future__ import annotations

from django.template.loader import render_to_string

from notifications import tests_language_machtiging_bevestigd as machtiging
from notifications.email_queue.render_language import presentatietaal
from orders import tests_services_language_factuurmail as factuur
from orders.services import invoice_email as factuurmail

STOP = {
    "nl": "Stop je, dan stopt de incasso vanzelf mee. Kom je er niet uit, mail ons gerust.",
    "en": "If you stop, the direct debit stops automatically as well. If you have any questions,"
    " feel free to email us.",
    "de": "Wenn du beendest, endet auch die Lastschrift automatisch. Wenn du nicht weiterkommst,"
    " schreib uns gern eine E-Mail.",
    "fr": "Si vous arrêtez, le prélèvement s’arrête automatiquement aussi. En cas de question,"
    " n’hésitez pas à nous écrire.",
}
VOORAANKONDIGING = {
    "nl": "Dit bedrag wordt over 2 dagen automatisch van je rekening afgeschreven. Je hoeft niets"
    " te doen.",
    "en": "This amount will be debited from your account automatically in 2 days. You don’t need"
    " to do anything.",
    "de": "Dieser Betrag wird in 2 Tagen automatisch per Lastschrift von deinem Konto abgebucht."
    " Du musst nichts tun.",
    "fr": "Ce montant sera prélevé automatiquement sur votre compte dans 2 jours. Vous n’avez rien"
    " à faire.",
}


class MachtigingsmailIncassozinTests(machtiging.MachtigingBevestigdLanguageTests):
    test_nl_woordelijk_gelijk = None  # type: ignore[assignment]
    test_engels_duits_frans_in_de_mailtaal = None  # type: ignore[assignment]
    test_taal_van_request_lekt_niet = None  # type: ignore[assignment]

    def test_slotzin_in_de_mailtaal(self) -> None:
        _subject, nl = self.mail(None)
        self.assertIn(STOP["nl"], nl)
        for taal, zin in STOP.items():
            with self.subTest(taal=taal):
                _subject, tekst = self.mail(taal)
                self.assertIn(zin, tekst)
                if taal != "nl":
                    self.assertNotIn(STOP["nl"], tekst)


class FactuurmailVooraankondigingTests(factuur.FactuurmailTaalTests):
    test_directe_factuurmail_in_de_documenttaal = None  # type: ignore[assignment]
    test_knop_betaald_en_zonder_naam = None  # type: ignore[assignment]
    test_datums_in_de_notatie_van_de_mailtaal = None  # type: ignore[assignment]
    test_buiten_mailrender_nl = None  # type: ignore[assignment]

    def test_vooraankondiging_in_de_mailtaal_html_en_tekst(self) -> None:
        for taal, zin in VOORAANKONDIGING.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                ctx = factuurmail._build_invoice_email_context(self.invoice)
                ctx["direct_debit_notice"] = True
                html = " ".join(render_to_string("emails/invoice_email.html", ctx).split())
                tekst = render_to_string("emails/invoice_email.txt", ctx)
                self.assertIn(zin, html)
                self.assertIn(zin, tekst)
                if taal != "nl":
                    self.assertNotIn(VOORAANKONDIGING["nl"], html + tekst)
