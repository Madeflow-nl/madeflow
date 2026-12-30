"""Cadeaumails in de taal van de ontvanger: vastgelegde context en onderwerpen (COMMIT_78T021).

De ontvanger heeft vaak geen account. De taal is die van het verzoek dat de mail veroorzaakt
(aanmelden, bevestigklik, opnieuw sturen: de ontvanger zelf; doorgeven: de gever, zoals het
voorbeeld dat hij zag), onder de vrijgaveregel. De doorgeefmail volgt de taal van de
cadeaubestelling. De wachtrij rendert onderwerp en knop in die taal.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.forward_mail import forward_delivery_key, render_forward_mail
from gifts.services.mail_content import (
    render_gift_confirm_mail,
    render_gift_mail,
    render_gift_preview,
)
from gifts.services.mail_dispatch import schedule_gift_mail
from gifts.services.signup import request_gift_signup
from gifts.tests_services_forward_mail import ForwardMailBase
from gifts.tests_services_mail_dispatch import _GiftDispatchBase
from notifications.communication_models import CommunicationContext
from notifications.email_queue.render_language import CONTEXT_REF_KEY, presentatietaal
from notifications.email_queue.tasks import send_email_task
from orders.models import Order

ONDERWERP_CADEAU = {
    "nl": "Een broodje als cadeautje, voor jou!",
    "en": "A bread roll as a gift, just for you!",
    "de": "Ein Brötchen als Geschenk, für dich!",
    "fr": "Un petit pain en cadeau, rien que pour vous !",
}
ONDERWERP_BEVESTIG = {
    "nl": "Bevestig je aanmelding bij {naam}",
    "en": "Confirm your sign-up with {naam}",
    "de": "Bestätige deine Anmeldung bei {naam}",
    "fr": "Confirmez votre inscription chez {naam}",
}
ONDERWERP_DOORGEGEVEN = {
    "nl": "Sam geeft je een broodje als cadeautje",
    "en": "Sam is giving you a bread roll as a gift",
    "de": "Sam schenkt dir ein Brötchen",
    "fr": "Sam vous offre un petit pain en cadeau",
}
ONDERWERP_DOORGEVEN = {
    "nl": "Een klein gebaar kan verder rijzen",
    "en": "A small gesture can rise further",
    "de": "Eine kleine Geste kann weiter aufgehen",
    "fr": "Un petit geste peut lever plus loin",
}
#: Bevestigmail (78T022): HTML | platte tekst (genormaliseerde witruimte).
BEVESTIGMAIL = {
    "nl": (
        "Nog één klik, dan is je cadeaubroodje onderweg.",
        ">Nog één stap</p>",
        ">Bevestig je aanmelding.</h1>",
        "Hoi Lea, wat leuk dat je je hebt aangemeld.",
        "Klik op de knop hieronder om te bevestigen dat dit jouw e-mailadres is. Daarna sturen we "
        "je meteen een tweede mail met je persoonlijke code voor een gratis cadeaubroodje.",
        ">Van mij, voor jou</strong>",
        '<span lang="nl">Gebakken op het erf.</span>',
        "Heb je je niet aangemeld? Dan kun je deze mail negeren. Zonder bevestiging ontvang je "
        "niets van ons.",
        "Een warme groet,",
        "Je ontvangt deze mail omdat dit adres is aangemeld via de website van {naam}.",
    ),
    "en": (
        "One more click and your gift roll is on its way.",
        ">One more step</p>",
        ">Confirm your sign-up.</h1>",
        "Hi Lea, how lovely that you have signed up.",
        "Click the button below to confirm that this is your email address.",
        ">From me, for you</strong>",
        "Warm regards,",
        "You are receiving this email because this address was signed up via the website of {naam}.",
    ),
    "de": (
        ">Bestätige deine Anmeldung.</h1>",
        "Hallo Lea, wie schön, dass du dich angemeldet hast.",
        "Klick auf den Button unten",
        "Herzliche Grüße,",
    ),
    "fr": (
        ">Confirmez votre inscription.</h1>",
        "Bonjour Lea, nous sommes ravis de votre inscription.",
        "Cliquez sur le bouton ci-dessous",
        "Bien chaleureusement,",
    ),
}
BEVESTIGMAIL_TEKST = {
    "nl": ("Nog één stap", "Hoi Lea, wat leuk", "Klik op de link hieronder", "Van mij, voor jou"),
    "en": ("One more step", "Hi Lea, how lovely", "Click the link below", "From me, for you"),
    "de": (
        "Noch ein Schritt",
        "Hallo Lea, wie schön",
        "Klick auf den Link unten",
        "Von mir, für dich",
    ),
    "fr": (
        "Encore une étape",
        "Bonjour Lea, nous sommes ravis",
        "Cliquez sur le lien",
        "De ma part",
    ),
}
#: Cadeaumail, kop en aanhef (78T023): aanmelding | doorgegeven (voorbeeld met gever Sam).
CADEAUMAIL_KOP = {
    "nl": (
        (
            "Dit broodje is helemaal voor jou. Je code is 90 dagen geldig.",
            " Een warm welkom </p>",
            " Een broodje als cadeautje. </h1>",
            "Hoi Lea, wat leuk dat je erbij bent.",
            "Dit broodje is helemaal voor jou. Met jouw code kies je eenvoudig wanneer je het komt "
            "ophalen.",
            'alt="Een broodje met een gouden strik"',
        ),
        (
            "Sam wil jou blij maken met een cadeautje. Je code is 90 dagen geldig.",
            " Een klein gebaar voor jou </p>",
            " Sam geeft je een broodje als cadeautje. </h1>",
            " Hoi Anne, </p>",
            "Sam wil jou blij maken met een cadeautje. Daarom krijg je een heerlijk broodje uit onze "
            "bakkerij.",
        ),
    ),
    "en": (
        (
            "This bread roll is all yours. Your code is valid for 90 days.",
            " A warm welcome </p>",
            " A bread roll as a gift. </h1>",
            "Hi Lea, lovely to have you with us.",
            'alt="A bread roll with a golden bow"',
        ),
        (
            " A small gesture for you </p>",
            " Sam is giving you a bread roll as a gift. </h1>",
            " Hi Anne, </p>",
            "Sam wants to treat you to a gift. That is why you are getting a delicious bread roll",
        ),
    ),
    "de": (
        (" Ein herzliches Willkommen </p>", "Hallo Lea, wie schön, dass du dabei bist."),
        (" Sam schenkt dir ein Brötchen. </h1>", " Hallo Anne, </p>"),
    ),
    "fr": (
        (
            " Un accueil chaleureux </p>",
            "Bonjour Lea, nous sommes ravis de vous compter parmi nous.",
        ),
        (" Sam vous offre un petit pain en cadeau. </h1>", " Bonjour Anne, </p>"),
    ),
}
#: Cadeaumail, code en slot (78T024): aanmelding HTML | voorbeeld HTML | platte tekst aanmelding.
CADEAUMAIL_SLOT = {
    "nl": (
        (
            ">Jouw persoonlijke cadeaucode</p>",
            "Goed voor 1 gratis cadeaubroodje, te bestellen tot en met {datum}. Geen aankoop nodig.",
            "Een warme groet,",
            "Je ontvangt deze mail omdat dit adres een cadeaumail heeft aangevraagd.",
        ),
        (
            "Met deze code bestel je één gratis cadeaubroodje, tot en met {datum}. Kies zelf wanneer "
            "je het bij {naam} komt ophalen. Je hoeft verder niets te kopen.",
            "Dit cadeau meldt je niet aan voor onze nieuwsbrieven.",
            "Je ontvangt dit cadeau op verzoek van Sam.",
        ),
        ("Een warm welkom", "Hoi Lea, wat leuk dat je erbij bent.", "JOUW PERSOONLIJKE CADEAUCODE"),
    ),
    "en": (
        (
            ">Your personal gift code</p>",
            "Good for 1 free gift roll, to order up to and including {datum}. No purchase needed.",
            "Warm regards,",
            "You are receiving this email because this address requested a gift email.",
        ),
        (
            "With this code, you can order one free gift roll up to and including {datum}.",
            "This gift does not sign you up for our newsletters.",
            "You are receiving this gift at the request of Sam.",
        ),
        ("A warm welcome", "Hi Lea, lovely to have you with us.", "YOUR PERSONAL GIFT CODE"),
    ),
    "de": (
        (">Dein persönlicher Gutscheincode</p>", "bestellbar bis einschließlich {datum}."),
        ("Du bekommst dieses Geschenk auf Wunsch von Sam.",),
        ("Ein herzliches Willkommen", "DEIN PERSÖNLICHER GUTSCHEINCODE"),
    ),
    "fr": (
        (">Votre code cadeau personnel</p>", "à commander jusqu’au {datum} inclus."),
        ("Vous recevez ce cadeau à la demande de Sam.",),
        ("Un accueil chaleureux", "VOTRE CODE CADEAU PERSONNEL"),
    ),
}


def voorbeeld_vervalt(test: _GiftDispatchBase) -> datetime:
    """Het voorbeeld rekent 90 dagen vanaf nu (render_gift_preview)."""
    return timezone.now() + timedelta(days=90)


class CadeaumailTaalTests(_GiftDispatchBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.enterContext(override_settings(MAIL_CONTEXT_EMISSION=True))

    def plan(self, taal: str, actie: object) -> CommunicationContext:
        from unittest.mock import patch

        with (
            patch("gifts.services.mail_dispatch.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
            translation.override(taal),
        ):
            actie()  # type: ignore[operator]
        context: CommunicationContext = enqueue.call_args.kwargs["communication_context"]
        self.assertIsInstance(context, CommunicationContext)
        self.assertEqual(context.event_key, enqueue.call_args.kwargs["idempotency_key"])
        return context

    def verstuur(self, context: CommunicationContext, mail_type: str) -> str:
        delivery = GiftDelivery.objects.get(tenant=self.tenant, delivery_key=context.event_key)
        send_email_task(
            tenant_id=self.tenant.pk,
            mail_type=mail_type,
            recipient=context.recipient,
            context_ids={"delivery_id": delivery.pk, CONTEXT_REF_KEY: context.pk},
            # Eigen transportsleutel per taal: de Redis-dedup kent de vorige ronde nog.
            idempotency_key=f"{context.event_key}:{context.language}",
        )
        return str(mail.outbox[-1].subject)

    def test_cadeaumail_in_de_taal_van_het_verzoek(self) -> None:
        for taal, onderwerp in ONDERWERP_CADEAU.items():
            with self.subTest(taal=taal):
                GiftDelivery.objects.filter(tenant=self.tenant).delete()
                CommunicationContext.objects.filter(tenant=self.tenant).delete()
                context = self.plan(taal, lambda: schedule_gift_mail(self.tenant, self.intent))
                self.assertEqual(context.language, taal)
                self.assertEqual(self.verstuur(context, "gift_signup"), onderwerp)

    def test_bevestigmail_in_de_taal_van_de_aanmelder(self) -> None:
        for taal, onderwerp in ONDERWERP_BEVESTIG.items():
            with self.subTest(taal=taal):
                context = self.plan(
                    taal,
                    lambda taal=taal: request_gift_signup(
                        self.tenant,
                        self.grant.campaign_id,
                        f"lid-{taal}@example.com",
                        newsletter_requested=True,
                    ),
                )
                self.assertEqual(context.language, taal)
                self.assertTrue(context.event_key.startswith("gift:confirm:"))
                self.assertEqual(
                    self.verstuur(context, "gift_signup_confirm"),
                    onderwerp.format(naam=self.tenant.name),
                )

    def test_bevestigmail_sjabloon_in_de_mailtaal(self) -> None:
        GiftCampaign.objects.filter(pk=self.grant.campaign_id).update(
            persoonlijke_alinea="Gebakken op het erf."
        )
        GiftGrant.objects.filter(pk=self.grant.pk).update(first_name="Lea")
        for taal, regels in BEVESTIGMAIL.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                inhoud = render_gift_confirm_mail(self.tenant, self.grant.pk)
                html = " ".join(inhoud.html.split())
                tekst = " ".join(inhoud.plain.split())
                for regel in regels:
                    self.assertIn(regel.format(naam=self.tenant.name), html)
                for regel in BEVESTIGMAIL_TEKST[taal]:
                    self.assertIn(regel, tekst)
                self.assertIn(f'<html lang="{taal}"', html)

    def test_cadeaumail_kop_en_aanhef_in_de_mailtaal(self) -> None:
        GiftGrant.objects.filter(pk=self.grant.pk).update(first_name="Lea")
        for taal, (aanmelding, doorgegeven) in CADEAUMAIL_KOP.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                html = " ".join(render_gift_mail(self.tenant, self.grant.pk).html.split())
                for regel in aanmelding:
                    self.assertIn(regel, html)
                voorbeeld = render_gift_preview(
                    self.tenant, self.grant.campaign_id, giver_name="Sam", first_name="Anne"
                )
                html = " ".join(voorbeeld.html.split())
                for regel in doorgegeven:
                    self.assertIn(regel, html)

    def test_cadeaumail_code_en_slot_in_de_mailtaal(self) -> None:
        from core.language_dates import taaldatum
        from gifts.services.links import last_order_day

        GiftGrant.objects.filter(pk=self.grant.pk).update(first_name="Lea")
        for taal, (aanmelding, doorgegeven, tekst) in CADEAUMAIL_SLOT.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                datum = taaldatum(last_order_day(self.grant.expires_at), "j F Y")
                inhoud = render_gift_mail(self.tenant, self.grant.pk)
                voorbeeld = render_gift_preview(
                    self.tenant, self.grant.campaign_id, giver_name="Sam", first_name="Anne"
                )
                html = " ".join(inhoud.html.split())
                for regel in aanmelding:
                    self.assertIn(regel.format(datum=datum), html)
                html = " ".join(voorbeeld.html.split())
                vb_datum = taaldatum(last_order_day(voorbeeld_vervalt(self)), "j F Y")
                for regel in doorgegeven:
                    self.assertIn(regel.format(datum=vb_datum, naam=self.tenant.name), html)
                plat = " ".join(inhoud.plain.split())
                for regel in tekst:
                    self.assertIn(regel, plat)
                if taal == "de":
                    self.assertRegex(datum, r"^\d{1,2}\. [A-Z]")

    def test_niet_vrijgegeven_taal_wordt_de_standaardtaal(self) -> None:
        context = self.plan("es", lambda: schedule_gift_mail(self.tenant, self.intent))
        self.assertEqual(context.language, "nl")
        self.assertEqual(self.verstuur(context, "gift_signup"), ONDERWERP_CADEAU["nl"])

    def test_voorbeeld_van_de_gever_in_zijn_taal(self) -> None:
        for taal, onderwerp in ONDERWERP_DOORGEGEVEN.items():
            with self.subTest(taal=taal), translation.override(taal):
                inhoud = render_gift_preview(
                    self.tenant, self.grant.campaign_id, giver_name="Sam", first_name="Anne"
                )
                self.assertEqual(inhoud.subject, onderwerp)


#: Doorgeefmail (78T025): HTML | platte tekst.
DOORGEEFMAIL = {
    "nl": (
        (
            "Je hebt nog één cadeautje om door te geven: een eigen broodje voor iemand anders.",
            ">Nog één cadeautje over</p>",
            ">Een klein gebaar kan verder rijzen</h1>",
            "Misschien ken je iemand die je ook zo’n warm welkom gunt.",
            "Diegene krijgt een persoonlijke code en kiest zelf wanneer het broodje wordt opgehaald.",
            "Geef een broodje door",
            "Doorgeven kan tot en met {datum}.",
            "Je ontvangt deze mail omdat je een cadeaubroodje bij ons hebt opgehaald.",
        ),
        ("Nog één cadeautje over", "Geef een broodje door: https://", "Een warme groet,"),
    ),
    "en": (
        (
            ">One gift left</p>",
            ">A small gesture can rise further</h1>",
            "Perhaps you know someone you would also like to give such a warm welcome.",
            "Pass on a bread roll",
            "You can pass it on up to and including {datum}.",
            "You are receiving this email because you collected a gift roll from us.",
        ),
        ("One gift left", "Pass on a bread roll: https://", "Warm regards,"),
    ),
    "de": (
        (">Noch ein Geschenk übrig</p>", "Weitergeben kannst du bis einschließlich {datum}."),
        ("Noch ein Geschenk übrig", "Gib ein Brötchen weiter: https://"),
    ),
    "fr": (
        (">Encore un cadeau à offrir</p>", "Vous pouvez l’offrir jusqu’au {datum} inclus."),
        ("Encore un cadeau à offrir", "Offrez un petit pain: https://"),
    ),
}


class DoorgeefmailTaalTests(ForwardMailBase):
    def test_doorgeefmail_in_de_taal_van_de_cadeaubestelling(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        for taal, onderwerp in ONDERWERP_DOORGEVEN.items():
            with self.subTest(taal=taal), override_settings(MAIL_CONTEXT_EMISSION=True):
                GiftDelivery.objects.filter(tenant=self.tenant).delete()
                Order.objects.filter(pk=self.order.pk).update(language=taal)
                enqueue = self.run_cron()
                context = enqueue.call_args.kwargs["communication_context"]
                self.assertEqual(context.language, taal)
                self.assertEqual(context.event_key, forward_delivery_key(self.grant.pk))
                CommunicationContext.objects.filter(tenant=self.tenant).delete()
                delivery = GiftDelivery.objects.get(tenant=self.tenant)
                with presentatietaal(taal):
                    self.assertEqual(
                        render_forward_mail(self.tenant, delivery.pk).subject, onderwerp
                    )

    def test_doorgeefmail_sjabloon_in_de_mailtaal(self) -> None:
        from core.language_dates import taaldatum
        from gifts.services.forward_mail import schedule_forward_mail
        from gifts.services.links import last_order_day

        self.assertTrue(
            schedule_forward_mail(self.tenant, self.grant.pk, today=timezone.localdate())
        )
        delivery = GiftDelivery.objects.get(tenant=self.tenant)
        for taal, (html_regels, tekst_regels) in DOORGEEFMAIL.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                datum = taaldatum(last_order_day(self.grant.expires_at), "j F Y")
                inhoud = render_forward_mail(self.tenant, delivery.pk)
                html = " ".join(inhoud.html.split())
                for regel in html_regels:
                    self.assertIn(regel.format(datum=datum), html)
                plat = " ".join(inhoud.plain.split())
                for regel in tekst_regels:
                    self.assertIn(regel, plat)
