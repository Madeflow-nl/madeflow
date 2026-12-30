"""reserveer_vandaag: vastleggen onder slot, order voor vandaag en Mollie (gemockt)."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest import mock, skipUnless

from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from production.models import OnlineReservering, ReserveringUitkomst, StockProduction
from production.services import reserveer_vandaag as reserveer_module
from production.services.reserveer_vandaag import (
    BetalingNietGestart,
    BetalingWordtGestart,
    Klant,
    NetVerkocht,
    NietOnlineTeReserveren,
    ReserverenNietMogelijk,
    reserveer_vandaag,
    samenvatting,
    uitkomst_voor_klant,
)
from production.services.winkelstand import winkelstand
from products.models import PriceCategory, Product, ProductPrice, VatCategory

# FrozenTimeMixin: woensdag 6 mei 2026 12:00.
NU = timezone.make_aware(datetime(2026, 5, 6, 12, 0))
OPEN = {"3": {"open": True, "from": "08:00", "until": "17:00"}}
KLANT = Klant(naam="Test Klant", email="klant@voorbeeld.nl", telefoon="0612345678")
SERVICE = "production.services.reserveer_vandaag.PaymentService"


class ReserveerOpzet(FrozenTimeMixin, TwoTenantTestCase):
    """Open winkel, reserveren aan en één brood met twee stuks vrij. Ook voor de viewtests."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.vandaag_te_koop_publiek = True
        self.tenant.vandaag_reserveren = True
        self.tenant.save(update_fields=["vandaag_te_koop_publiek", "vandaag_reserveren"])
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
            is_winkel=True,
            opening_schedule=OPEN,
        )
        self.brood = self._brood("Desem", ligt_er=2)

    def _brood(self, naam: str, *, ligt_er: int, tenant: Any = None) -> Product:
        tenant = tenant or self.tenant
        vat = self.vat_laag if tenant == self.tenant else self.other_vat_laag
        cat = self.price_category if tenant == self.tenant else self.other_price_category
        product = Product.objects.create(
            tenant=tenant, name=naam, sku=f"SKU-{naam}", is_active=True, vat_category=vat
        )
        ProductPrice.objects.create(product=product, category=cat, price=Decimal("5.50"))
        StockProduction.objects.create(
            tenant=tenant, product=product, production_date=NU.date(), quantity=ligt_er
        )
        return product

    def _reserveer(self, keuze: dict[int, int], *, sleutel: str | None = None) -> Any:
        with mock.patch(SERVICE) as service:
            service.return_value.create_payment.return_value = (None, "https://mollie.test/pay")
            service.return_value.get_pending_checkout_url.return_value = "https://mollie.test/pay"
            return reserveer_vandaag(
                self.tenant,
                keuze,
                KLANT,
                idempotency_key=sleutel or str(uuid.uuid4()),
                terug_url=lambda token: f"https://shop.test/terug/{token}/",
                webhook_url="https://shop.test/api/payments/webhook/",
                nu=NU,
            )

    def _vrij(self) -> int:
        regels = {r.product_id: r for r in winkelstand(self.tenant, NU.date(), nu=NU)}
        return regels[self.brood.pk].vrij


class ReserveerVandaagTests(ReserveerOpzet):
    def test_vastleggen_maakt_order_vastlegging_en_betaallink(self) -> None:
        resultaat = self._reserveer({self.brood.pk: 1})
        order = resultaat.order
        self.assertEqual(resultaat.checkout_url, "https://mollie.test/pay")
        self.assertEqual((order.status, order.payment_method), ("pending", "mollie"))
        self.assertEqual((order.pickup_date, order.pickup_location), (NU.date(), self.winkel))
        self.assertEqual(order.created_via, "vandaag_reservering")
        self.assertEqual(order.online_reservering.vast_tot, NU + timedelta(minutes=5))
        self.assertEqual(self._vrij(), 1)

    def test_meer_dan_vrij_is_net_verkocht_en_maakt_niets_aan(self) -> None:
        with self.assertRaises(NetVerkocht) as fout:
            self._reserveer({self.brood.pk: 3})
        self.assertEqual(fout.exception.vrij, {self.brood.pk: 2})
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_laatste_brood_kan_maar_een_keer(self) -> None:
        self._reserveer({self.brood.pk: 2})
        with self.assertRaises(NetVerkocht):
            self._reserveer({self.brood.pk: 1})
        self.assertEqual(OnlineReservering.objects.filter(tenant=self.tenant).count(), 1)

    def test_betaalde_reservering_maakt_het_brood_niet_weer_vrij(self) -> None:
        # Koude blik 15 nov: betaald telde als 'besteld' en hoogde zo 'ligt er' op.
        order = self._reserveer({self.brood.pk: 2}).order
        Order.objects.filter(pk=order.pk).update(status="processing")
        self.assertEqual(self._vrij(), 0)
        with self.assertRaises(NetVerkocht):
            self._reserveer({self.brood.pk: 1})

    def test_productiedagen_vooraf_houden_de_vastlegging_op_vandaag(self) -> None:
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        order = self._reserveer({self.brood.pk: 2}).order
        order.refresh_from_db()
        self.assertEqual(order.production_date, NU.date())
        with self.assertRaises(NetVerkocht):
            self._reserveer({self.brood.pk: 1})

    def test_brood_dat_vandaag_niet_kan_geeft_nette_weigering_zonder_order(self) -> None:
        # Koude blik 15 nov, bevinding 2b: eerst een 500.
        Product.objects.filter(pk=self.brood.pk).update(available_days=[5])  # alleen vrijdag
        with self.assertRaises(NietOnlineTeReserveren):
            self._reserveer({self.brood.pk: 1})
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
        self.assertEqual(self._vrij(), 2)

    def test_getypt_mailadres_geeft_geen_klantkorting(self) -> None:
        # Koude blik 15 nov, bevinding 3: de korting van een account hoort niet bij een mailadres.
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        self.customer.email = KLANT.email
        self.customer.save(update_fields=["email"])
        CustomerAccount.objects.create(
            user=User.objects.create_user(username="vaste-klant"),
            tenant=self.tenant,
            customer=self.customer,
            discount_percentage=Decimal("100"),
        )
        order = self._reserveer({self.brood.pk: 1}).order
        self.assertGreater(order.total, Decimal("0"))

    def test_tweede_tik_tegelijk_krijgt_de_eerste_poging(self) -> None:
        sleutel = str(uuid.uuid4())
        eerste = self._reserveer({self.brood.pk: 1}, sleutel=sleutel)
        vooraf = reserveer_module.Reservering(eerste.order, "https://mollie.test/pay", "")
        # Eerste blik ziet nog niets (de andere tik is bezig), vastleggen botst op de sleutel.
        with mock.patch.object(reserveer_module, "_herhaling", side_effect=[None, vooraf]):
            tweede = self._reserveer({self.brood.pk: 1}, sleutel=sleutel)
        self.assertEqual(tweede.order.pk, eerste.order.pk)

    def test_herhaling_zonder_betaallink_vraagt_even_geduld(self) -> None:
        sleutel = str(uuid.uuid4())
        self._reserveer({self.brood.pk: 1}, sleutel=sleutel)
        with mock.patch(SERVICE) as service:
            service.return_value.get_pending_checkout_url.return_value = None
            with self.assertRaises(BetalingWordtGestart):
                reserveer_vandaag(
                    self.tenant,
                    {self.brood.pk: 1},
                    KLANT,
                    idempotency_key=sleutel,
                    terug_url=lambda t: t,
                    webhook_url="https://x.test/",
                    nu=NU,
                )

    def test_zelfde_sleutel_geeft_dezelfde_order(self) -> None:
        sleutel = str(uuid.uuid4())
        eerste = self._reserveer({self.brood.pk: 1}, sleutel=sleutel)
        tweede = self._reserveer({self.brood.pk: 1}, sleutel=sleutel)
        self.assertEqual(eerste.order.pk, tweede.order.pk)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)

    def test_uitgezet_of_winkel_dicht_weigert(self) -> None:
        self.tenant.vandaag_reserveren = False
        self.tenant.save(update_fields=["vandaag_reserveren"])
        with self.assertRaises(ReserverenNietMogelijk):
            self._reserveer({self.brood.pk: 1})
        self.tenant.vandaag_reserveren = True
        self.tenant.save(update_fields=["vandaag_reserveren"])
        self.winkel.opening_schedule = {}
        self.winkel.save(update_fields=["opening_schedule"])
        with self.assertRaises(ReserverenNietMogelijk):
            self._reserveer({self.brood.pk: 1})

    def test_product_van_andere_bakkerij_is_niet_te_reserveren(self) -> None:
        vreemd = self._brood("Vreemd", ligt_er=5, tenant=self.other_tenant)
        with self.assertRaises(NetVerkocht):
            self._reserveer({vreemd.pk: 1})
        self.assertFalse(Order.objects.exists())

    def test_aantal_nul_wordt_geweigerd(self) -> None:
        with self.assertRaises(NetVerkocht):
            self._reserveer({self.brood.pk: 0})

    def test_mollie_fout_geeft_brood_meteen_vrij(self) -> None:
        with mock.patch(SERVICE) as service:
            service.return_value.create_payment.side_effect = MollieError("stuk")
            with self.assertRaises(BetalingNietGestart):
                reserveer_vandaag(
                    self.tenant,
                    {self.brood.pk: 2},
                    KLANT,
                    idempotency_key=str(uuid.uuid4()),
                    terug_url=lambda token: token,
                    webhook_url="https://shop.test/api/payments/webhook/",
                    nu=NU,
                )
        reservering = OnlineReservering.objects.get(tenant=self.tenant)
        self.assertEqual(reservering.uitkomst, ReserveringUitkomst.VERLOPEN)
        self.assertEqual(self._vrij(), 2)


@skipUnless(connection.vendor == "postgresql", "rijslot bestaat alleen op PostgreSQL")
class ReserveerVandaagGelijktijdigTests(FrozenTimeMixin, TransactionTestCase):
    """Twee klanten tegelijk op het laatste brood: precies één krijgt het."""

    def setUp(self) -> None:
        super().setUp()
        # De opzet leunt op Tenant.load() (pk=1, uit migratie core 0002). Een eerdere
        # TransactionTestCase leegt de hele database, dus in de volledige run was hij
        # weg (16 nov 2026). Zelfde gegevens als die migratie (+ 0034 onboarding).
        # serialized_rollback botst hier met de contenttypes die flush opnieuw maakt.
        # Prijs- en btw-categorie zoals TwoTenantTestCase ze voor de tweede bakkerij maakt.
        tenant, _ = Tenant.objects.get_or_create(
            pk=1,
            defaults={
                "slug": "default",
                "name": "Default",
                "order_prefix": "BLU",
                "onboarding_completed": True,
            },
        )
        PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        VatCategory.objects.get_or_create(
            tenant=tenant, slug="laag", defaults={"name": "BTW Laag", "rate": "0.09"}
        )

    def test_twee_tegelijk_op_het_laatste_brood(self) -> None:
        # MadeFlowTestCase zet zijn vaste rijen (gebruiker, klant, btw) in setUpTestData; die
        # draait hier niet vanzelf. Een wegwerp-subklasse houdt die klasse-attributen weg van
        # de echte ReserveerVandaagTests.
        class _Basis(ReserveerVandaagTests):
            pass

        _Basis.setUpTestData()
        basis = _Basis(methodName="test_aantal_nul_wordt_geweigerd")
        basis.setUp()
        self.addCleanup(basis.tearDown)
        basis.brood = basis._brood("Laatste", ligt_er=1)
        start = threading.Barrier(2)
        uitkomsten: list[str] = []

        def klant() -> None:
            start.wait()
            try:
                basis._reserveer({basis.brood.pk: 1})
                uitkomsten.append("gelukt")
            except NetVerkocht:
                uitkomsten.append("net verkocht")
            finally:
                connection.close()

        draden = [threading.Thread(target=klant) for _ in range(2)]
        for draad in draden:
            draad.start()
        for draad in draden:
            draad.join()
        self.assertEqual(sorted(uitkomsten), ["gelukt", "net verkocht"])


class SamenvattingEnUitkomstTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_samenvatting_neemt_naam_en_prijs_van_de_server_en_kapt_af_op_vrij(self) -> None:
        with mock.patch("production.services.vandaag_te_koop.timezone.now", return_value=NU):
            (regel,) = samenvatting(self.tenant, {self.brood.pk: 5, 999999: 1})
        self.assertEqual((regel.naam, regel.aantal), ("Desem", 2))
        self.assertEqual(regel.totaal, regel.prijs * 2)

    def test_uitkomst_voor_klant_volgt_order_en_reservering(self) -> None:
        order = self._reserveer({self.brood.pk: 1}).order
        self.assertEqual(uitkomst_voor_klant(order), "wachten")
        order.status = "processing"
        self.assertEqual(uitkomst_voor_klant(order), "betaald")
        order.status = "failed"
        self.assertEqual(uitkomst_voor_klant(order), "mislukt")
        order.online_reservering.uitkomst = ReserveringUitkomst.TERUGBETAALD
        self.assertEqual(uitkomst_voor_klant(order), "terugbetaald")
