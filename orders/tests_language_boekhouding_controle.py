"""Het scherm Boekhouding-controle in vier talen (BO04T112 en verder)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.models import AccountingConfig, AccountingDriftFinding, DriftStatus, RecordType
from orders.tests_language_hulp import BestellingTaalTestCase

CONTROLE = {
    "nl": ("Boekhouding-controle</h1>", "1 afwijking<", "We lezen elke nacht je gesyncte boekingen")
    + ("Geboekt € 100,00 · verwacht € 109,00", "Dit klopt, niet meer melden")
    + ("Eerder verklaard (1)", ">Verklaard<", "dagomzet 01-05-2026"),
    "en": ("Accounting check</h1>", "1 discrepancy<", "Every night we read your synced bookings")
    + ("Booked € 100.00 · expected € 109.00", "This is correct, stop reporting")
    + ("Previously explained (1)", ">Explained<"),
    "de": (
        "Buchhaltungskontrolle</h1>",
        "1 Abweichung<",
        "Wir lesen jede Nacht deine synchronisierten",
    )
    + ("Gebucht € 100,00 · erwartet € 109,00", "Das stimmt, nicht mehr melden")
    + ("Bereits erklärt (1)", ">Erklärt<"),
    "fr": (
        "Contrôle de la comptabilité</h1>",
        "1 écart<",
        "Chaque nuit, nous relisons vos écritures",
    )
    + ("Comptabilisé € 100,00 · attendu € 109,00", "C’est correct, ne plus signaler")
    + ("Déjà justifié (1)", ">Justifié<"),
}
ALLEEN_NL = (
    "Boekhouding-controle</h1>",
    "1 afwijking<",
    "Dit klopt, niet meer melden",
    ">Verklaard<",
)


@override_settings(ALLOWED_HOSTS=["*"])
class BoekhoudingControleTaalTests(BestellingTaalTestCase):
    def maak_bevinding(self, record_id: int) -> None:
        AccountingDriftFinding.objects.create(
            tenant=self.tenant,
            record_type=RecordType.DAILY_REVENUE,
            record_id=record_id,
            record_date=date(2026, 5, 1),
            label="dagomzet 01-05-2026",
            status=DriftStatus.AMOUNT_MISMATCH,
            expected_total=Decimal("109.00"),
            booked_total=Decimal("100.00"),
            checked_at=timezone.make_aware(datetime(2026, 6, 1, 23, 0)),
        )

    def test_afwijkingen_en_verklaard_per_taal(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "administration_id": "1", "expires_at": 9999999999},
        )
        self.maak_bevinding(1)
        self.maak_bevinding(2)
        url = reverse("orders:boekhouding_controle")
        self.client_voor("nl").post(url, {"record_type": RecordType.DAILY_REVENUE, "record_id": 2})
        for taal, regels in CONTROLE.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


PAKKETTEN = {
    "nl": ("1 dag geboekt", "1 factuur geboekt", "Gekoppeld: MadeFlow boekt hier", ">Zelf boeken<")
    + ("1 boeking stond nog niet in het pakket", "Dagomzet van "),
    "en": ("1 day booked", "1 invoice booked", "Linked: MadeFlow books here", ">Book yourself<")
    + ("1 booking was not yet in the accounting software", "Daily revenue of "),
    "de": ("1 Tag gebucht", "1 Rechnung gebucht", "Verknüpft: MadeFlow bucht hier")
    + (">Selbst buchen<", "1 Buchung stand noch nicht", "Tagesumsatz vom "),
    "fr": ("1 jour comptabilisé", "1 facture comptabilisée", "Lié : MadeFlow comptabilise ici")
    + (
        ">À comptabiliser vous-même<",
        "1 écriture n’était pas encore",
        "Chiffre d’affaires du jour du ",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class PakkettenTaalTests(BestellingTaalTestCase):
    """COMMIT_6e: per pakket en "zelf boeken" in vier talen (batch BO08T158)."""

    def test_pakketten_en_zelf_boeken_per_taal(self) -> None:
        from orders.models import DailyRevenue
        from orders.tests_services_accounting_scope import _invoice

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", is_active=True)
        for when, status, provider in ((date(2026, 5, 1), "synced", "exact"),
                                       (date(2026, 5, 2), "self_booked", "")):  # fmt: skip
            DailyRevenue.objects.create(
                tenant=self.tenant, date=when, total_incl_vat=Decimal("10.90"),
                accounting_sync_status=status, accounting_provider=provider,
            )  # fmt: skip
        _invoice(self.tenant, "2026-0001", date(2026, 5, 1), accounting_sync_status="synced",
                 accounting_provider="exact")  # fmt: skip
        url = reverse("orders:boekhouding_controle")
        for taal, regels in PAKKETTEN.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
