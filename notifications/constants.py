from __future__ import annotations

from django.utils.translation import gettext_noop

EMAIL_TYPES: dict[str, dict[str, str]] = {
    "order_confirmation": {"label": gettext_noop("Bestelbevestiging"), "urgency": "high"},
    "order_confirmation_on_account": {
        "label": gettext_noop("Bestelbevestiging (op rekening)"),
        "urgency": "high",
    },
    "payment_failed": {"label": gettext_noop("Betaling mislukt"), "urgency": "high"},
    "payment_received": {"label": gettext_noop("Betaalbevestiging"), "urgency": "medium"},
    "payment_received_on_account": {
        "label": gettext_noop("Betaling ontvangen"),
        "urgency": "medium",
    },
    "order_ready_pickup": {"label": gettext_noop("Klaar voor afhaal"), "urgency": "high"},
    "ready_for_pickup": {"label": gettext_noop("Klaar voor afhaal"), "urgency": "high"},
    "order_shipped": {"label": gettext_noop("Pakket verzonden"), "urgency": "high"},
    "baking_reminder": {"label": gettext_noop("Bakherinnering"), "urgency": "low"},
    "order_reminder": {"label": gettext_noop("Bestelherinnering"), "urgency": "low"},
    "review_rating": {"label": gettext_noop("Review uitnodiging"), "urgency": "low"},
    "review_google": {"label": gettext_noop("Google Review uitnodiging"), "urgency": "low"},
    "account_welcome": {"label": gettext_noop("Account welkomstmail"), "urgency": "medium"},
    "invoice": {"label": gettext_noop("Factuur"), "urgency": "high"},
    "credit_invoice": {"label": gettext_noop("Creditfactuur"), "urgency": "high"},
    "payment_reminder": {"label": gettext_noop("Betalingsherinnering"), "urgency": "high"},
    "bakery_new_order": {"label": gettext_noop("Nieuwe bestelling (bakker)"), "urgency": "medium"},
    "pickup_date_changed": {"label": gettext_noop("Afhaaldatum gewijzigd"), "urgency": "high"},
    "pickup_location_changed": {
        "label": gettext_noop("Afhaallocatie gewijzigd"),
        "urgency": "high",
    },
    "auto_recurring_order_created": {
        "label": gettext_noop("Vaste bestelling ingepland"),
        "urgency": "low",
    },
    "recurring_levering_samengevoegd": {
        "label": gettext_noop("Levering bij een losse bestelling gevoegd"),
        "urgency": "low",
    },
    "auto_recurring_paused": {
        "label": gettext_noop("Herhaling gepauzeerd"),
        "urgency": "low",
    },
    "recurring_extra_added": {
        "label": gettext_noop("Eenmalig product toegevoegd"),
        "urgency": "low",
    },
    "recurring_order_adjusted": {
        "label": gettext_noop("Klaarstaande bestelling eenmalig aangepast"),
        "urgency": "low",
    },
    "recurring_schedule_changed": {
        "label": gettext_noop("Vaste bestelling aangepast"),
        "urgency": "low",
    },
    "recurring_closure_shifted": {
        "label": gettext_noop("Vaste bestelling verschoven door sluiting"),
        "urgency": "medium",
    },
    "recurring_mandate_request": {
        "label": gettext_noop("Bevestig je vaste bestelling"),
        "urgency": "medium",
    },
    "recurring_mandate_confirmed": {
        "label": gettext_noop("Vaste bestelling bevestigd"),
        "urgency": "medium",
    },
    "recurring_schedule_created": {
        "label": gettext_noop("Vaste bestelling aangemaakt"),
        "urgency": "medium",
    },
    "recurring_schedule_stopped": {
        "label": gettext_noop("Vaste bestelling gestopt"),
        "urgency": "medium",
    },
    "recurring_niet_ingepland_bakker": {
        "label": gettext_noop("Afwijkende levering paste niet helemaal (bakker)"),
        "urgency": "medium",
    },
    "recurring_start_mislukt_bakker": {
        "label": gettext_noop("Betaalde vaste bestelling kon niet starten (bakker)"),
        "urgency": "high",
    },
    "boekhouding_terugles_bakker": {
        "label": gettext_noop("Boekhoudpakket wijkt af van MadeFlow (bakker)"),
        "urgency": "high",
    },
    "recurring_mandate_withdrawn": {
        "label": gettext_noop("Aanvraag vaste bestelling ingetrokken"),
        "urgency": "low",
    },
    "recurring_mandate_expired": {
        "label": gettext_noop("Aanvraag vaste bestelling vervallen"),
        "urgency": "low",
    },
    "recurring_activation_reminder": {
        "label": gettext_noop("Nog één klik voor je vaste bestelling"),
        "urgency": "medium",
    },
    "recurring_activation_done": {
        "label": gettext_noop("Vaste bestelling staat aan"),
        "urgency": "medium",
    },
    "recurring_activation_not_started": {
        "label": gettext_noop("Vaste bestelling niet gestart"),
        "urgency": "low",
    },
    "recurring_order_cancelled_by_closure": {
        "label": gettext_noop("Vaste bestelling vervalt door sluiting"),
        "urgency": "high",
    },
}
