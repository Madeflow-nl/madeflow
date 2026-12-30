"""Mail met de gratis retourcode in de taal van de bestelling (76T002).

Onderwerp, preheader, banner, aanhef, codezin en knop volgen de taal van de bestelling; de
taal van de bakker die de code verstuurt lekt niet. Het bericht van de bakker en de code
blijven letterlijk. NL woordelijk gelijk aan vóór de batch.
"""

from __future__ import annotations

from decimal import Decimal

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from orders.services.retour_code import maak_retourcode
from orders.tests_retour_helpers import maak_heen_zending

VERWACHT = {
    "nl": (
        "Gratis retour voor bestelling #{nr}",
        (
            "Je kunt je bestelling gratis terugsturen.",
            "Gratis retour",
            "Hoi Lotte,",
            "Met deze code stuur je bestelling #{nr} gratis terug. "
            "Hij werkt één keer en is 30 dagen geldig.",
            "Retour aanmelden",
        ),
    ),
    "en": (
        "Free return for order #{nr}",
        (
            "You can return your order free of charge.",
            "Free return",
            "Hi Lotte,",
            "With this code you can return order #{nr} free of charge. "
            "It works once and is valid for 30 days.",
            "Register return",
        ),
    ),
    "de": (
        "Kostenlose Rücksendung für Bestellung #{nr}",
        (
            "Du kannst deine Bestellung kostenlos zurückschicken.",
            "Kostenlose Rücksendung",
            "Hallo Lotte,",
            "Mit diesem Code schickst du Bestellung #{nr} kostenlos zurück. "
            "Er funktioniert einmal und ist 30 Tage gültig.",
            "Rücksendung anmelden",
        ),
    ),
    "fr": (
        "Retour gratuit pour la commande #{nr}",
        (
            "Vous pouvez renvoyer votre commande gratuitement.",
            "Retour gratuit",
            "Bonjour Lotte,",
            "Avec ce code, vous renvoyez gratuitement la commande #{nr}. "
            "Il ne fonctionne qu’une seule fois et reste valable 30 jours.",
            "Déclarer le retour",
        ),
    ),
}


@override_settings(MAIL_CONTEXT_EMISSION=True)
class RetourcodeMailTaalTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.name = "Lotte Visser"
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["name", "email"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
        )
        self.order.set_tracking_token()
        self.order.save()
        maak_heen_zending(self.tenant, self.order)

    def _mail(self, taal: str) -> EmailMultiAlternatives:
        Order.objects.filter(pk=self.order.pk).update(language=taal)
        self.order.refresh_from_db()
        mail.outbox.clear()
        # De bakker werkt in een andere taal; die mag niet in de klantmail komen.
        with translation.override("de" if taal != "de" else "en"):
            maak_retourcode(self.order, "Sorry, verkeerde maling.", self.user)
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        return bericht

    def test_mail_in_de_taal_van_de_bestelling(self) -> None:
        nr = self.order.order_number
        for taal, (onderwerp, zinnen) in VERWACHT.items():
            with self.subTest(taal=taal):
                bericht = self._mail(taal)
                self.assertEqual(bericht.subject, onderwerp.format(nr=nr))
                html = str(bericht.alternatives[0][0])
                for zin in zinnen:
                    self.assertIn(zin.format(nr=nr), html)
                self.assertIn("Sorry, verkeerde maling.", html)
