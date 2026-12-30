"""Mailtypes en -statussen in de backoffice in vier talen (BO06T046 en verder)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from customers.tests_language_hulp import KlantTaalTestCase
from notifications.models import EmailDeliveryLog
from notifications.services.email_type_labels import label_for

TALEN = ("nl", "en", "de", "fr")
# (soort mail, nl, en, de, fr): de naam van een soort mail op de klantpagina en in de tijdlijn.
MAILTYPES = [
    (
        "account_welcome",
        "Welkomstmail",
        "Welcome email",
        "Willkommens-E-Mail",
        "E-mail de bienvenue",
    ),
    (
        "consumer_welcome",
        "Welkomstmail (klant)",
        "Welcome email (customer)",
        "Willkommens-E-Mail (Kunde)",
        "E-mail de bienvenue (client)",
    ),
    (
        "staff_invitation",
        "Medewerker-uitnodiging",
        "Staff invitation",
        "Einladung für Mitarbeitende",
        "Invitation de collaborateur",
    ),
    (
        "order_confirmation_on_account",
        "Bestelbevestiging (op rekening)",
        "Order confirmation (on account)",
        "Bestellbestätigung (auf Rechnung)",
        "Confirmation de commande (sur facture)",
    ),
    (
        "payment_received_on_account",
        "Betaling ontvangen",
        "Payment received",
        "Zahlung erhalten",
        "Paiement reçu",
    ),
    (
        "order_reminder",
        "Bestel-herinnering",
        "Order reminder",
        "Bestellerinnerung",
        "Rappel de commande",
    ),
    (
        "bakery_new_order",
        "Nieuwe bestelling (bakker)",
        "New order (baker)",
        "Neue Bestellung (Bäcker)",
        "Nouvelle commande (boulanger)",
    ),
    (
        "order_confirmation",
        "Bestelbevestiging",
        "Order confirmation",
        "Bestellbestätigung",
        "Confirmation de commande",
    ),
    (
        "ready_for_pickup",
        "Mail dat de bestelling klaarligt",
        "Email that the order is ready",
        "E-Mail, dass die Bestellung bereitliegt",
        "E-mail indiquant que la commande est prête",
    ),
    (
        "order_cancelled",
        "Annuleringsmail",
        "Cancellation email",
        "Stornierungs-E-Mail",
        "E-mail d’annulation",
    ),
    (
        "checkout_reminder",
        "Herinnering om af te rekenen",
        "Reminder to check out",
        "Erinnerung zum Bezahlen",
        "Rappel pour finaliser le paiement",
    ),
    (
        "payment_reminder",
        "Betaalherinnering",
        "Payment reminder",
        "Zahlungserinnerung",
        "Rappel de paiement",
    ),
    (
        "payment_failed",
        "Mail over een mislukte betaling",
        "Email about a failed payment",
        "E-Mail zu einer fehlgeschlagenen Zahlung",
        "E-mail concernant un paiement échoué",
    ),
    ("invoice", "Factuur", "Invoice", "Rechnung", "Facture"),
    ("baking_reminder", "Bakherinnering", "Baking reminder", "Backerinnerung", "Rappel de fournée"),
    (
        "review_rating",
        "Vraag om een beoordeling",
        "Request for a review",
        "Bitte um eine Bewertung",
        "Demande d’avis",
    ),
    (
        "review_google",
        "Vraag om een Google-review",
        "Request for a Google review",
        "Bitte um eine Google-Bewertung",
        "Demande d’avis Google",
    ),
    ("kassa_receipt", "Kassabon", "Receipt", "Bon", "Ticket"),
    ("magic_link_login", "Inloglink", "Login link", "Anmeldelink", "Lien de connexion"),
    ("newsletter", "Nieuwsbrief", "Newsletter", "Newsletter", "Newsletter"),
    (
        "workshop_aanvraag_bevestiging",
        "Bevestiging workshopaanvraag",
        "Workshop request confirmation",
        "Bestätigung der Workshop-Anfrage",
        "Confirmation de la demande d’atelier",
    ),
    (
        "support_question_confirmation",
        "Bevestiging supportvraag",
        "Support question confirmation",
        "Bestätigung der Supportanfrage",
        "Confirmation de la demande d’assistance",
    ),
    (
        "order_modified",
        "Bestelling gewijzigd",
        "Order changed",
        "Bestellung geändert",
        "Commande modifiée",
    ),
    (
        "order_shipped",
        "Bestelling verzonden",
        "Order shipped",
        "Bestellung versendet",
        "Commande expédiée",
    ),
    (
        "order_ingepakt",
        "Mail dat de bestelling is ingepakt",
        "Email that the order has been packed",
        "E-Mail, dass die Bestellung verpackt wurde",
        "E-mail indiquant que la commande a été emballée",
    ),
    (
        "order_payment_request",
        "Betaalverzoek",
        "Payment request",
        "Zahlungsaufforderung",
        "Demande de paiement",
    ),
    (
        "invoice_reminder",
        "Herinnering factuur",
        "Invoice reminder",
        "Rechnungserinnerung",
        "Rappel de facture",
    ),
    ("credit_invoice", "Creditfactuur", "Credit note", "Gutschrift", "Avoir"),
    (
        "tenant_vacation_skip_notice",
        "Mail over de vakantiesluiting",
        "Email about the holiday closure",
        "E-Mail zur Urlaubsschließung",
        "E-mail concernant la fermeture pour congés",
    ),
    (
        "auto_recurring_order_created",
        "Levering uit de vaste bestelling klaargezet",
        "Delivery from the recurring order prepared",
        "Lieferung aus der wiederkehrenden Bestellung vorbereitet",
        "Livraison de la commande récurrente préparée",
    ),
    (
        "auto_recurring_paused",
        "Vaste bestelling gepauzeerd",
        "Recurring order paused",
        "Wiederkehrende Bestellung pausiert",
        "Commande récurrente mise en pause",
    ),
    (
        "recurring_schedule_created",
        "Vaste bestelling gestart",
        "Recurring order started",
        "Wiederkehrende Bestellung gestartet",
        "Commande récurrente démarrée",
    ),
    (
        "recurring_schedule_changed",
        "Vaste bestelling gewijzigd",
        "Recurring order changed",
        "Wiederkehrende Bestellung geändert",
        "Commande récurrente modifiée",
    ),
    (
        "recurring_schedule_stopped",
        "Vaste bestelling gestopt",
        "Recurring order stopped",
        "Wiederkehrende Bestellung beendet",
        "Commande récurrente arrêtée",
    ),
    (
        "recurring_order_adjusted",
        "Levering uit de vaste bestelling aangepast",
        "Delivery from the recurring order adjusted",
        "Lieferung aus der wiederkehrenden Bestellung angepasst",
        "Livraison de la commande récurrente ajustée",
    ),
    (
        "recurring_extra_added",
        "Extra bij de vaste bestelling",
        "Extra with the recurring order",
        "Zusatz zur wiederkehrenden Bestellung",
        "Ajout à la commande récurrente",
    ),
    (
        "recurring_levering_samengevoegd",
        "Levering bij een losse bestelling gevoegd",
        "Delivery added to a one-off order",
        "Lieferung zu einer Einzelbestellung hinzugefügt",
        "Livraison ajoutée à une commande ponctuelle",
    ),
    (
        "recurring_closure_shifted",
        "Levering verschoven door een sluiting",
        "Delivery moved due to a closure",
        "Lieferung wegen einer Schließung verschoben",
        "Livraison reportée en raison d’une fermeture",
    ),
    (
        "recurring_order_cancelled_by_closure",
        "Levering vervalt door een sluiting",
        "Delivery cancelled due to a closure",
        "Lieferung entfällt wegen einer Schließung",
        "Livraison annulée en raison d’une fermeture",
    ),
    (
        "recurring_activation_reminder",
        "Herinnering om de vaste bestelling te activeren",
        "Reminder to activate the recurring order",
        "Erinnerung, die wiederkehrende Bestellung zu aktivieren",
        "Rappel pour activer la commande récurrente",
    ),
    (
        "recurring_activation_done",
        "Vaste bestelling geactiveerd",
        "Recurring order activated",
        "Wiederkehrende Bestellung aktiviert",
        "Commande récurrente activée",
    ),
    (
        "recurring_activation_not_started",
        "Vaste bestelling niet gestart",
        "Recurring order not started",
        "Wiederkehrende Bestellung nicht gestartet",
        "Commande récurrente non démarrée",
    ),
    (
        "recurring_mandate_request",
        "Verzoek om een incassomachtiging",
        "Request for a direct debit mandate",
        "Anfrage für ein Lastschriftmandat",
        "Demande de mandat de prélèvement",
    ),
    (
        "recurring_mandate_confirmed",
        "Incassomachtiging bevestigd",
        "Direct debit mandate confirmed",
        "Lastschriftmandat bestätigt",
        "Mandat de prélèvement confirmé",
    ),
    (
        "recurring_mandate_expired",
        "Incassomachtiging verlopen",
        "Direct debit mandate expired",
        "Lastschriftmandat abgelaufen",
        "Mandat de prélèvement expiré",
    ),
    (
        "recurring_mandate_withdrawn",
        "Incassomachtiging ingetrokken",
        "Direct debit mandate withdrawn",
        "Lastschriftmandat widerrufen",
        "Mandat de prélèvement révoqué",
    ),
    (
        "recurring_niet_ingepland_bakker",
        "Melding aan de bakker: levering niet ingepland",
        "Notice to the baker: delivery not scheduled",
        "Hinweis an den Bäcker: Lieferung nicht eingeplant",
        "Avis au boulanger : livraison non planifiée",
    ),
    (
        "recurring_start_mislukt_bakker",
        "Melding aan de bakker: start vaste bestelling mislukt",
        "Notice to the baker: recurring order failed to start",
        "Hinweis an den Bäcker: Start der wiederkehrenden Bestellung fehlgeschlagen",
        "Avis au boulanger : échec du démarrage de la commande récurrente",
    ),
    (
        "retour_aangemeld",
        "Retour aangemeld",
        "Return registered",
        "Retoure angemeldet",
        "Retour enregistré",
    ),
    ("retour_label", "Retourlabel", "Return label", "Retourenlabel", "Étiquette de retour"),
    ("recept_download", "Recept (pdf)", "Recipe (PDF)", "Rezept (PDF)", "Recette (PDF)"),
    (
        "cadeaubon",
        "Cadeaubon (code)",
        "Gift voucher (code)",
        "Gutschein (Code)",
        "Bon cadeau (code)",
    ),
    (
        "retour_terugbetaald",
        "Retour terugbetaald",
        "Return refunded",
        "Retoure erstattet",
        "Retour remboursé",
    ),
    (
        "herroeping_ontvangen",
        "Ontvangstbevestiging herroeping",
        "Withdrawal acknowledgement",
        "Eingangsbestätigung des Widerrufs",
        "Accusé de réception de la rétractation",
    ),
    (
        "herroeping_bakker",
        "Melding aan de bakker: herroeping ontvangen",
        "Notice to the baker: withdrawal received",
        "Hinweis an den Bäcker: Widerruf eingegangen",
        "Avis au boulanger : rétractation reçue",
    ),
    (
        "gift_signup",
        "Aanmelding voor een cadeau",
        "Gift sign-up",
        "Anmeldung für ein Geschenk",
        "Inscription pour un cadeau",
    ),
    (
        "gift_signup_confirm",
        "Bevestiging cadeau-aanmelding",
        "Gift sign-up confirmation",
        "Bestätigung der Geschenk-Anmeldung",
        "Confirmation d’inscription cadeau",
    ),
    (
        "gift_signup_bakker",
        "Cadeau-aanmelding (bakker)",
        "Gift sign-up (baker)",
        "Geschenk-Anmeldung (Bäcker)",
        "Inscription cadeau (boulanger)",
    ),
    (
        "gift_forward",
        "Cadeau doorgestuurd",
        "Gift forwarded",
        "Geschenk weitergeleitet",
        "Cadeau transféré",
    ),
    (
        "gift_referral",
        "Cadeau-uitnodiging",
        "Gift invitation",
        "Geschenk-Einladung",
        "Invitation cadeau",
    ),
    (
        "onboarding_test",
        "Test-mail (onboarding)",
        "Test email (onboarding)",
        "Test-E-Mail (Onboarding)",
        "E-mail de test (intégration)",
    ),
    (
        "baker_email_bounce",
        "Bounce-melding",
        "Bounce notice",
        "Bounce-Meldung",
        "Notification de rebond",
    ),
    (
        "queue_provider_alert",
        "Mail-provider-alert",
        "Mail provider alert",
        "Warnung des Mail-Providers",
        "Alerte du fournisseur de messagerie",
    ),
    (
        "refund_failed_owner",
        "Terugbetaling mislukt",
        "Refund failed",
        "Rückerstattung fehlgeschlagen",
        "Échec du remboursement",
    ),
]

# De soorten mail die het bestelzijpaneel toont.
PANEELTYPES = [
    (
        "payment_received",
        "Betaalbevestiging",
        "Payment confirmation",
        "Zahlungsbestätigung",
        "Confirmation de paiement",
    ),
    ("order_shipped", "Pakket verzonden", "Parcel shipped", "Paket versendet", "Colis expédié"),
    (
        "order_reminder",
        "Bestelherinnering",
        "Order reminder",
        "Bestellerinnerung",
        "Rappel de commande",
    ),
    (
        "review_rating",
        "Review uitnodiging",
        "Review invitation",
        "Einladung zur Bewertung",
        "Invitation à donner un avis",
    ),
    (
        "review_google",
        "Google Review uitnodiging",
        "Google review invitation",
        "Einladung zur Google-Bewertung",
        "Invitation à donner un avis Google",
    ),
    (
        "account_welcome",
        "Account welkomstmail",
        "Account welcome email",
        "Willkommens-E-Mail zum Konto",
        "E-mail de bienvenue du compte",
    ),
    (
        "payment_reminder",
        "Betalingsherinnering",
        "Payment reminder",
        "Zahlungserinnerung",
        "Rappel de paiement",
    ),
    (
        "pickup_date_changed",
        "Afhaaldatum gewijzigd",
        "Collection date changed",
        "Abholdatum geändert",
        "Date de retrait modifiée",
    ),
    (
        "pickup_location_changed",
        "Afhaallocatie gewijzigd",
        "Collection location changed",
        "Abholort geändert",
        "Lieu de retrait modifié",
    ),
    (
        "auto_recurring_order_created",
        "Vaste bestelling ingepland",
        "Recurring order scheduled",
        "Wiederkehrende Bestellung eingeplant",
        "Commande récurrente planifiée",
    ),
    (
        "auto_recurring_paused",
        "Herhaling gepauzeerd",
        "Recurrence paused",
        "Wiederholung pausiert",
        "Récurrence mise en pause",
    ),
    (
        "recurring_extra_added",
        "Eenmalig product toegevoegd",
        "One-off product added",
        "Einmaliges Produkt hinzugefügt",
        "Produit ponctuel ajouté",
    ),
    (
        "recurring_order_adjusted",
        "Klaarstaande bestelling eenmalig aangepast",
        "Ready order adjusted once",
        "Bereitstehende Bestellung einmalig angepasst",
        "Commande prête ajustée ponctuellement",
    ),
    (
        "recurring_schedule_changed",
        "Vaste bestelling aangepast",
        "Recurring order changed",
        "Wiederkehrende Bestellung geändert",
        "Commande récurrente modifiée",
    ),
    (
        "recurring_levering_samengevoegd",
        "Levering bij een losse bestelling gevoegd",
        "Delivery added to a one-off order",
        "Lieferung zu einer Einzelbestellung hinzugefügt",
        "Livraison ajoutée à une commande ponctuelle",
    ),
    (
        "recurring_closure_shifted",
        "Vaste bestelling verschoven door sluiting",
        "Recurring order moved due to closure",
        "Wiederkehrende Bestellung wegen Schließung verschoben",
        "Commande récurrente reportée en raison d’une fermeture",
    ),
    (
        "recurring_mandate_request",
        "Bevestig je vaste bestelling",
        "Confirm your recurring order",
        "Bestätige deine wiederkehrende Bestellung",
        "Confirmez votre commande récurrente",
    ),
    (
        "recurring_mandate_confirmed",
        "Vaste bestelling bevestigd",
        "Recurring order confirmed",
        "Wiederkehrende Bestellung bestätigt",
        "Commande récurrente confirmée",
    ),
    (
        "recurring_schedule_created",
        "Vaste bestelling aangemaakt",
        "Recurring order created",
        "Wiederkehrende Bestellung angelegt",
        "Commande récurrente créée",
    ),
    (
        "recurring_niet_ingepland_bakker",
        "Afwijkende levering paste niet helemaal (bakker)",
        "Deviating delivery did not fit entirely (baker)",
        "Abweichende Lieferung passte nicht ganz (Bäcker)",
        "La livraison modifiée n’a pas pu être entièrement planifiée (boulanger)",
    ),
    (
        "recurring_start_mislukt_bakker",
        "Betaalde vaste bestelling kon niet starten (bakker)",
        "Paid recurring order could not start (baker)",
        "Bezahlte wiederkehrende Bestellung konnte nicht starten (Bäcker)",
        "La commande récurrente payée n’a pas pu démarrer (boulanger)",
    ),
    (
        "recurring_mandate_withdrawn",
        "Aanvraag vaste bestelling ingetrokken",
        "Recurring order request withdrawn",
        "Anfrage für wiederkehrende Bestellung zurückgezogen",
        "Demande de commande récurrente retirée",
    ),
    (
        "recurring_mandate_expired",
        "Aanvraag vaste bestelling vervallen",
        "Recurring order request expired",
        "Anfrage für wiederkehrende Bestellung abgelaufen",
        "Demande de commande récurrente expirée",
    ),
    (
        "recurring_activation_reminder",
        "Nog één klik voor je vaste bestelling",
        "One more click for your recurring order",
        "Noch ein Klick für deine wiederkehrende Bestellung",
        "Plus qu’un clic pour votre commande récurrente",
    ),
    (
        "recurring_activation_done",
        "Vaste bestelling staat aan",
        "Recurring order is on",
        "Wiederkehrende Bestellung ist aktiv",
        "La commande récurrente est activée",
    ),
    (
        "recurring_order_cancelled_by_closure",
        "Vaste bestelling vervalt door sluiting",
        "Recurring order cancelled due to closure",
        "Wiederkehrende Bestellung entfällt wegen Schließung",
        "Commande récurrente annulée en raison d’une fermeture",
    ),
]

STATUSSEN = {
    "nl": ("Bezorgd", "Bounced", "Tijdelijk mislukt", "Klacht (spam)"),
    "en": ("Delivered", "Bounced", "Temporarily failed", "Complaint (spam)"),
    "de": ("Zugestellt", "Unzustellbar", "Vorübergehend fehlgeschlagen", "Beschwerde (Spam)"),
    "fr": ("Distribué", "Non distribué", "Échec temporaire", "Plainte (spam)"),
}
ONBEKEND = {"nl": "Onbekend", "en": "Unknown", "de": "Unbekannt", "fr": "Inconnu"}


class MailTypeLabelTests(KlantTaalTestCase):
    def test_label_per_taal(self) -> None:
        for slug, *teksten in MAILTYPES:
            for taal, verwacht in zip(TALEN, teksten, strict=True):
                with self.subTest(slug=slug, taal=taal), translation.override(taal):
                    self.assertEqual(label_for(slug), verwacht)

    def test_onbekend_per_taal(self) -> None:
        for taal, verwacht in ONBEKEND.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(label_for(""), verwacht)


@override_settings(ALLOWED_HOSTS=["*"])
class MailTabTests(KlantTaalTestCase):
    def test_soort_en_status_in_de_tab_mail_per_taal(self) -> None:
        klant = self.maak_klant()
        gebeurtenissen = (
            EmailDeliveryLog.EventType.DELIVERED,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            EmailDeliveryLog.EventType.TEMPORARY_FAIL,
            EmailDeliveryLog.EventType.COMPLAINED,
        )
        for gebeurtenis in gebeurtenissen:
            EmailDeliveryLog.objects.create(
                tenant=self.tenant,
                event_type=gebeurtenis,
                recipient_email=klant.email,
                sender_domain="mail.example.com",
                email_type="order_confirmation",
            )
        url = reverse("customers:detail", args=[klant.pk]) + "?tab=mail"
        soorten = {rij[0]: rij[1:] for rij in MAILTYPES}["order_confirmation"]
        for index, taal in enumerate(TALEN):
            html = self.pagina(taal, url)
            with self.subTest(taal=taal, onderdeel="soort"):
                self.assertIn(f"<td>{soorten[index]}</td>", html)
            for status in STATUSSEN[taal]:
                with self.subTest(taal=taal, status=status):
                    self.assertIn(status, html)
            if taal != "nl":
                for status in STATUSSEN["nl"]:
                    if status not in STATUSSEN[taal]:
                        with self.subTest(taal=taal, nl=status):
                            self.assertNotIn(status, html)


@override_settings(ALLOWED_HOSTS=["*"])
class PaneelMailTests(KlantTaalTestCase):
    def test_soort_mail_in_het_bestelzijpaneel_per_taal(self) -> None:
        from notifications.webhook_service import get_delivery_status_for_order

        bestelling = self.maak_bestelling()
        for slug, *_ in PANEELTYPES:
            EmailDeliveryLog.objects.create(
                tenant=self.tenant,
                order_id=bestelling.pk,
                event_type=EmailDeliveryLog.EventType.DELIVERED,
                recipient_email="anna.proef@example.com",
                sender_domain="mail.example.com",
                email_type=slug,
            )
        for index, taal in enumerate(TALEN, start=1):
            with translation.override(taal):
                labels = {
                    r["email_type_key"]: r["email_type"]
                    for r in get_delivery_status_for_order(bestelling.pk)
                }
            for slug, *teksten in PANEELTYPES:
                with self.subTest(taal=taal, slug=slug):
                    self.assertEqual(labels[slug], teksten[index - 1])
