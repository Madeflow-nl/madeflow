"""Centrale mapping van `email_type` slug → NL-display-label.

Single source of truth voor mail-historie-rendering op het klantprofiel
(en eventueel andere overzichten). De keys hier komen uit de codebase-
grep van `email_type="..."` literals in productie-code (sinds COMMIT_9).

Onbekende slug → humanized-string fallback via `label_for()`. Dit is een
bewuste keuze (Tripwire T8): het webhook-pad kan in productie nieuwe
email_types introduceren zonder dat de UI breekt; ze tonen dan een
leesbare maar minder Nederlandse string totdat de mapping is uitgebreid.
"""

from __future__ import annotations

from django.utils.translation import gettext, gettext_noop

EMAIL_TYPE_LABELS: dict[str, str] = {
    # Auth / welkom
    "account_welcome": gettext_noop("Welkomstmail"),
    "consumer_welcome": gettext_noop("Welkomstmail (klant)"),
    "staff_invitation": gettext_noop("Medewerker-uitnodiging"),
    "staff_password_forgot": gettext_noop("Wachtwoord vergeten (medewerker)"),
    # Bestellingen
    "order_confirmation_on_account": gettext_noop("Bestelbevestiging (op rekening)"),
    "payment_received_on_account": gettext_noop("Betaling ontvangen"),
    "order_reminder": gettext_noop("Bestel-herinnering"),
    "bakery_new_order": gettext_noop("Nieuwe bestelling (bakker)"),
    # Klantmails rond een bestelling (sinds plan klant-tijdlijn, okt 2026)
    "order_confirmation": gettext_noop("Bestelbevestiging"),
    "ready_for_pickup": gettext_noop("Mail dat de bestelling klaarligt"),
    "order_ready_pickup": gettext_noop("Mail dat de bestelling klaarligt"),
    "order_cancelled": gettext_noop("Annuleringsmail"),
    "checkout_reminder": gettext_noop("Herinnering om af te rekenen"),
    "payment_reminder": gettext_noop("Betaalherinnering"),
    "payment_failed": gettext_noop("Mail over een mislukte betaling"),
    "invoice": gettext_noop("Factuur"),
    "baking_reminder": gettext_noop("Bakherinnering"),
    "review_rating": gettext_noop("Vraag om een beoordeling"),
    "review_google": gettext_noop("Vraag om een Google-review"),
    "kassa_receipt": gettext_noop("Kassabon"),
    "magic_link_login": gettext_noop("Inloglink"),
    "newsletter": gettext_noop("Nieuwsbrief"),
    "workshop_aanvraag_bevestiging": gettext_noop("Bevestiging workshopaanvraag"),
    "support_question_confirmation": gettext_noop("Bevestiging supportvraag"),
    "order_modified": gettext_noop("Bestelling gewijzigd"),
    "order_shipped": gettext_noop("Bestelling verzonden"),
    "order_ingepakt": gettext_noop("Mail dat de bestelling is ingepakt"),
    "order_payment_request": gettext_noop("Betaalverzoek"),
    "invoice_send": gettext_noop("Factuur"),
    "invoice_reminder": gettext_noop("Herinnering factuur"),
    "credit_invoice": gettext_noop("Creditfactuur"),
    "tenant_vacation_skip_notice": gettext_noop("Mail over de vakantiesluiting"),
    # Vaste bestelling
    "auto_recurring_order_created": gettext_noop("Levering uit de vaste bestelling klaargezet"),
    "auto_recurring_paused": gettext_noop("Vaste bestelling gepauzeerd"),
    "recurring_levering_samengevoegd": gettext_noop("Levering bij een losse bestelling gevoegd"),
    "recurring_schedule_created": gettext_noop("Vaste bestelling gestart"),
    "recurring_schedule_changed": gettext_noop("Vaste bestelling gewijzigd"),
    "recurring_schedule_stopped": gettext_noop("Vaste bestelling gestopt"),
    "recurring_order_adjusted": gettext_noop("Levering uit de vaste bestelling aangepast"),
    "recurring_extra_added": gettext_noop("Extra bij de vaste bestelling"),
    "recurring_closure_shifted": gettext_noop("Levering verschoven door een sluiting"),
    "recurring_order_cancelled_by_closure": gettext_noop("Levering vervalt door een sluiting"),
    "recurring_activation_reminder": gettext_noop(
        "Herinnering om de vaste bestelling te activeren"
    ),
    "recurring_activation_done": gettext_noop("Vaste bestelling geactiveerd"),
    "recurring_activation_not_started": gettext_noop("Vaste bestelling niet gestart"),
    "recurring_mandate_request": gettext_noop("Verzoek om een incassomachtiging"),
    "recurring_mandate_confirmed": gettext_noop("Incassomachtiging bevestigd"),
    "recurring_mandate_expired": gettext_noop("Incassomachtiging verlopen"),
    "recurring_mandate_withdrawn": gettext_noop("Incassomachtiging ingetrokken"),
    "recurring_niet_ingepland_bakker": gettext_noop(
        "Melding aan de bakker: levering niet ingepland"
    ),
    "recurring_start_mislukt_bakker": gettext_noop(
        "Melding aan de bakker: start vaste bestelling mislukt"
    ),
    "boekhouding_terugles_bakker": gettext_noop("Melding aan de bakker: boekhoudpakket wijkt af"),
    # Retour en cadeau
    "retour_aangemeld": gettext_noop("Retour aangemeld"),
    "retour_label": gettext_noop("Retourlabel"),
    "recept_download": gettext_noop("Recept (pdf)"),
    "cadeaubon": gettext_noop("Cadeaubon (code)"),
    "retour_terugbetaald": gettext_noop("Retour terugbetaald"),
    "herroeping_ontvangen": gettext_noop("Ontvangstbevestiging herroeping"),
    "herroeping_bakker": gettext_noop("Melding aan de bakker: herroeping ontvangen"),
    "gift_signup": gettext_noop("Aanmelding voor een cadeau"),
    "gift_signup_confirm": gettext_noop("Bevestiging cadeau-aanmelding"),
    "gift_signup_bakker": gettext_noop("Cadeau-aanmelding (bakker)"),
    "gift_forward": gettext_noop("Cadeau doorgestuurd"),
    "gift_referral": gettext_noop("Cadeau-uitnodiging"),
    "pakbon_print_gemist": "Melding aan de bakker: pakbon niet geprint",
    # Operationeel
    "onboarding_test": gettext_noop("Test-mail (onboarding)"),
    "baker_email_bounce": gettext_noop("Bounce-melding"),
    "queue_provider_alert": gettext_noop("Mail-provider-alert"),
    "refund_failed_owner": gettext_noop("Terugbetaling mislukt"),
}


def label_for(email_type: str) -> str:
    """Geef het label voor `email_type`-slug, in de taal van het verzoek.

    De waarden in ``EMAIL_TYPE_LABELS`` blijven de Nederlandse bron (``gettext_noop``) en
    worden hier vertaald. Onbekende slug → humanized-string (`snake_case` → `Snake case`).
    Lege string of None → "Onbekend".
    """
    if not email_type:
        return gettext("Onbekend")
    if email_type in EMAIL_TYPE_LABELS:
        return gettext(EMAIL_TYPE_LABELS[email_type])
    return email_type.replace("_", " ").capitalize()
