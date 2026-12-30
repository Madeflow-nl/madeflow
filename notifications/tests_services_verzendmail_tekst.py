"""Invulvelden in de verzendmails: nooit een template, altijd ge-escaped, fail-closed."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from notifications.models import Verzendmails
from notifications.services.verzendmail_tekst import (
    INGEPAKT,
    ONDERWEG,
    STANDAARD,
    effectieve_tekst,
    mail_waarden,
    onbekende_invulvelden,
    splits_aanhef,
    tekst_in_taal,
    vul_in_html,
    vul_in_tekst,
)

WAARDEN = {"voornaam": "Lotte", "inhoud": "2x speculaas", "bestelnummer": "PP-9"}


class VulInTests(SimpleTestCase):
    def test_vult_bekende_velden_in(self) -> None:
        html = vul_in_html("Hoi {voornaam}, je {inhoud} ({bestelnummer}).", WAARDEN)
        self.assertEqual(html, "<p>Hoi Lotte, je 2x speculaas (PP-9).</p>")

    def test_alinea_en_regeleinde(self) -> None:
        self.assertEqual(vul_in_html("a\nb\n\nc", {}), "<p>a<br>b</p>\n\n<p>c</p>")

    def test_html_van_de_bakker_wordt_tekst(self) -> None:
        html = vul_in_html('<script>x()</script><a href="javascript:y">z</a>', {})
        self.assertNotIn("<script>", html)
        self.assertNotIn("<a ", html)
        self.assertIn("&lt;script&gt;", html)

    def test_html_in_een_waarde_wordt_tekst(self) -> None:
        html = vul_in_html("Hoi {voornaam}", {"voornaam": "<b>Lotte</b>"})
        self.assertIn("&lt;b&gt;Lotte&lt;/b&gt;", html)

    def test_templatesyntax_wordt_niet_uitgevoerd(self) -> None:
        tekst = "{{ request.user }} {% debug %} {voornaam}"
        self.assertEqual(vul_in_html(tekst, WAARDEN), "<p>{{ request.user }} {% debug %} Lotte</p>")

    def test_onderwerp_is_platte_tekst_op_een_regel(self) -> None:
        self.assertEqual(vul_in_tekst("{voornaam},\nje doos", WAARDEN), "Lotte, je doos")

    def test_onbekende_invulvelden_worden_gevonden(self) -> None:
        self.assertEqual(
            onbekende_invulvelden("{voornaam} {ordernummer} {x} {x}"), ["ordernummer", "x"]
        )
        self.assertEqual(onbekende_invulvelden("geen velden, wel { losse } haak"), [" losse "])
        self.assertEqual(onbekende_invulvelden(STANDAARD[INGEPAKT]["tekst"]), [])
        self.assertEqual(onbekende_invulvelden(STANDAARD[ONDERWEG]["tekst"]), [])


class SplitsAanhefTests(SimpleTestCase):
    def test_korte_eerste_regel_met_komma_wordt_de_kop(self) -> None:
        self.assertEqual(
            splits_aanhef("Hoi {voornaam},\n\nJe pakje is onderweg."),
            ("Hoi {voornaam},", "Je pakje is onderweg."),
        )

    def test_eigen_tekst_zonder_aanhef_blijft_tekst(self) -> None:
        for tekst in (
            "Je pakje is onderweg, Lotte. Fijn!",  # één alinea
            "Lieve klant\n\nJe pakje is onderweg.",  # geen komma
            "Hoi,\nnog een regel\n\nRest.",  # twee regels
            "Dit is een veel te lange eerste zin die toevallig op een komma eindigt hoor,\n\nRest.",
        ):
            with self.subTest(tekst=tekst):
                self.assertEqual(splits_aanhef(tekst), ("", tekst))


class EffectieveTekstTests(TwoTenantTestCase):
    def test_zonder_instelling_of_leeg_veld_de_standaard(self) -> None:
        self.assertEqual(effectieve_tekst(None, INGEPAKT, "tekst"), STANDAARD[INGEPAKT]["tekst"])
        leeg = Verzendmails.objects.create(tenant=self.tenant, ingepakt_tekst="   ")
        self.assertEqual(effectieve_tekst(leeg, INGEPAKT, "tekst"), STANDAARD[INGEPAKT]["tekst"])

    def test_eigen_tekst_wint(self) -> None:
        eigen = Verzendmails.objects.create(tenant=self.tenant, onderweg_onderwerp="Daar gaat ie")
        self.assertEqual(effectieve_tekst(eigen, ONDERWEG, "onderwerp"), "Daar gaat ie")

    def test_opgeslagen_tekst_met_onbekend_veld_valt_terug_op_de_standaard(self) -> None:
        kapot = Verzendmails.objects.create(tenant=self.tenant, ingepakt_tekst="Hoi {klant}")
        with self.assertLogs("notifications.services.verzendmail_tekst", level="WARNING"):
            tekst = effectieve_tekst(kapot, INGEPAKT, "tekst")
        self.assertEqual(tekst, STANDAARD[INGEPAKT]["tekst"])

    def test_tekst_in_taal(self) -> None:
        # Standaard in de mailtaal; eigen tekst met NL-terugval blijft NL (76T016).
        self.assertEqual(
            tekst_in_taal(None, ONDERWEG, "onderwerp", "de"),
            ("Dein Paket ist auf dem Weg zu dir", "de"),
        )
        eigen = Verzendmails.objects.create(tenant=self.tenant, onderweg_onderwerp="Daar gaat ie")
        self.assertEqual(tekst_in_taal(eigen, ONDERWEG, "onderwerp", "nl"), ("Daar gaat ie", "nl"))
        eigen.nl_terugval = frozenset({"onderweg_onderwerp"})  # type: ignore[attr-defined]
        self.assertEqual(tekst_in_taal(eigen, ONDERWEG, "onderwerp", "fr"), ("Daar gaat ie", "nl"))

    def test_instelling_is_per_bakkerij(self) -> None:
        Verzendmails.objects.create(tenant=self.tenant, ondertekening="Marit")
        self.assertFalse(Verzendmails.objects.for_tenant(self.other_tenant).exists())
        self.assertEqual(Verzendmails.objects.for_tenant(self.tenant).get().ondertekening, "Marit")


class MailWaardenTests(TwoTenantTestCase):
    def _order(self, verzenddag: date) -> object:
        from orders.models import Order, OrderLine
        from products.models import Product

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="brievenbuspakje",
            status="processing",
            order_date=timezone.now(),
            delivery_date=verzenddag,
            total=Decimal("10"),
            order_number="PP-7",
            shipping_name="Lotte Visser",
        )
        for naam, aantal, verzend in (
            ("Speculaas", 2, False),
            ("Kruidnoten", 1, False),
            ("Porto", 1, True),
        ):
            product = Product.objects.create(tenant=self.tenant, name=naam, is_shipping_fee=verzend)
            OrderLine.objects.create(
                order=order, product=product, quantity=aantal, unit_price=Decimal("1")
            )
        return order

    def test_waarden_uit_de_bestelling(self) -> None:
        donderdag = date(2026, 10, 8)
        waarden = mail_waarden(self._order(donderdag), vandaag=donderdag)
        self.assertEqual(waarden["voornaam"], "Test")  # de besteller, niet de verzendnaam
        self.assertEqual(waarden["inhoud"], "2x Speculaas en 1x Kruidnoten")
        self.assertEqual(waarden["verzenddag"], "vandaag")
        self.assertEqual(waarden["aankomst"], "morgen")
        self.assertEqual(waarden["bestelnummer"], "PP-7")

    def test_zonder_klantnaam_de_verzendnaam(self) -> None:
        order = self._order(date(2026, 10, 8))
        self.customer.name = ""
        self.customer.save(update_fields=["name"])
        order.refresh_from_db()  # type: ignore[attr-defined]
        self.assertEqual(mail_waarden(order, vandaag=date(2026, 10, 8))["voornaam"], "Lotte")

    def test_zaterdag_verzonden_komt_maandag(self) -> None:
        zaterdag = date(2026, 10, 10)
        waarden = mail_waarden(self._order(zaterdag), vandaag=date(2026, 10, 8))
        self.assertEqual(waarden["verzenddag"], "op zaterdag 10 oktober")
        self.assertEqual(waarden["aankomst"], "op maandag 12 oktober")

    def test_onderweg_rekent_vanaf_de_dag_van_verzenden(self) -> None:
        dinsdag, donderdag = date(2026, 10, 6), date(2026, 10, 8)
        order = self._order(donderdag)
        self.assertEqual(mail_waarden(order, vandaag=dinsdag)["aankomst"], "op vrijdag 9 oktober")
        self.assertEqual(
            mail_waarden(order, vandaag=dinsdag, al_verzonden=True)["aankomst"], "morgen"
        )
