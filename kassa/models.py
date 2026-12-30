"""Modellen voor de kassa-app.

`KassaSettings`: per-tenant kassa-instellingen, vandaag het vergrendel-gedrag
van het kassascherm (auto-vergrendelen na inactiviteit + vergrendelen na elke
verkoop). Auto-aangemaakt door de post_save signal in `kassa/signals.py` zodat
elke tenant gegarandeerd een record heeft. Patroon: `payments.TenantPaymentSettings`.
"""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet
from kassa.models_bonprinter import BonPrinter as BonPrinter  # re-export (ADR-0024)
from kassa.models_bonprinter import PrintBrug as PrintBrug  # re-export (ADR-0024)
from kassa.models_bonprinter import PrintJob as PrintJob  # re-export (ADR-0024)
from kassa.models_bonprinter import PrintRoute as PrintRoute  # re-export (ADR-0024)
from kassa.models_kaslade import BetalingKaslade as BetalingKaslade  # re-export (PLAN_KASLADES)
from kassa.models_kaslade import Kaslade as Kaslade  # re-export (PLAN_KASLADES)
from kassa.models_kaslade import KasladeLocatie as KasladeLocatie  # re-export (PLAN_KASLADES)

# Het meetlint van de plattegrond. De vloer is FLOOR_WIDTH bij FLOOR_HEIGHT
# eenheden groot en UNITS_PER_METER eenheden zijn een meter, dus 8,00 bij 7,20
# meter. Alles op de vloer (tafels, muren, toonbank) rekent in deze eenheden en
# niet in pixels: hetzelfde plan klopt dan op een iPad en op een telefoon, en de
# editor kan een muurlengte in meters tonen zonder gok.
FLOOR_WIDTH = 1000
FLOOR_HEIGHT = 900
UNITS_PER_METER = 125
# De zaal is per bakkerij in te stellen; dit zijn de grenzen waarbinnen dat mag.
# 375 eenheden is 3 meter (kleiner is geen zaal meer), 3000 is 24 meter.
FLOOR_MIN = 375
FLOOR_MAX = 3000
# De vorm van de zaal zelf. Bij "rond" is de vloer een ovaal binnen dezelfde
# breedte en diepte; even breed als diep geeft dus een cirkel.
FLOOR_SHAPES = (
    ("rechthoek", "Rechthoek"),
    ("rond", "Rond"),
)
FLOOR_SHAPE_VALUES = tuple(waarde for waarde, _ in FLOOR_SHAPES)
# Vastklikken gebeurt op een halve meter; fijner is met een vinger niet te doen.
SNAP_UNITS = UNITS_PER_METER // 2
# Maat van een tafel, in dezelfde eenheden: standaard ongeveer 90 cm, met een
# ondergrens waarop het bedrag nog leesbaar is en een bovengrens die in de zaal
# past. Breedte en diepte staan los van elkaar, zodat een tafel ook ovaal of
# langwerpig kan zijn; de vorm (rond of hoekig) blijft een aparte keuze.
TABLE_SIZE_DEFAULT = 110
# Kleuren die je aan een onderdeel of tafel kunt geven. Een vaste lijst uit de
# huisstijl in plaats van een vrije kleurkiezer: zo blijft een zaal die iemand
# zelf inricht bij het huis passen. Leeg betekent: de standaardkleur van dat soort.
FLOOR_COLORS = (
    ("", "Standaard"),
    ("#452b17", "Donkerbruin"),
    ("#B45309", "Accent"),
    ("#d8c5b6", "Zand"),
    ("#f3efed", "Licht"),
    ("#6b8e5a", "Groen"),
    ("#c17a6b", "Terracotta"),
)
FLOOR_COLOR_VALUES = tuple(waarde for waarde, _ in FLOOR_COLORS)
TABLE_SIZE_MIN = 70
TABLE_SIZE_MAX = 260


class KassaSettings(models.Model):
    """Per-tenant instellingen voor het kassascherm.

    Het vergrendel-gedrag, de vorm van de zaal, en de twee bedragen die als rem
    op de kassa staan: `max_free_amount` (hoogste losse bedrag, anti-vingerfout)
    en `kassatelling_meldgrens` (vanaf welk kasverschil een reden verplicht is).
    Die meldgrens staat hier en niet op `Kastelling` zelf: het is een keuze van
    de bakkerij die voor elke toekomstige telling geldt, geen keuze per telling.
    Pincode-login zelf leeft op `TenantStaff` (per-medewerker pin); deze
    instellingen bepalen wanneer het scherm terugvalt naar het pincode-slot.
    """

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="kassa_settings",
    )
    floor_width = models.PositiveSmallIntegerField(
        default=FLOOR_WIDTH,
        help_text="Breedte van de zaal in vloer-eenheden (125 is een meter).",
    )
    floor_height = models.PositiveSmallIntegerField(
        default=FLOOR_HEIGHT,
        help_text="Diepte van de zaal in vloer-eenheden; gelijk aan de breedte is vierkant.",
    )
    floor_shape = models.CharField(
        max_length=10,
        choices=FLOOR_SHAPES,
        default="rechthoek",
        help_text="Vorm van de zaal: rechthoekig of rond.",
    )
    auto_lock_after_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Vergrendel het kassascherm automatisch na zoveel minuten "
            "inactiviteit. Leeg = automatisch vergrendelen staat uit."
        ),
    )
    lock_after_each_sale = models.BooleanField(
        default=False,
        help_text="Vergrendel het kassascherm direct na elke afgeronde verkoop.",
    )
    max_free_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Maximaal los bedrag dat in één keer aan de kassa mag worden "
            "aangeslagen (anti-vingerfout). Leeg = de standaard van € 250,00."
        ),
    )
    kassatelling_meldgrens = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("10.00"),
        help_text=(
            "Boven dit verschil (in euro's, in beide richtingen) is een reden "
            "verplicht bij het opslaan van een kassatelling."
        ),
    )
    # Bonprinters (ADR-0024): de zaak bepaalt zelf wanneer de klantbon uitkomt, en of de la
    # bij contant vanzelf opengaat. "La open" als losse knop werkt altijd.
    KLANTBON_CHOICES = [
        ("vragen", "Vragen na afrekenen"),
        ("altijd", "Altijd printen"),
        ("nooit", "Nooit printen"),
    ]
    klantbon_printen = models.CharField(max_length=10, choices=KLANTBON_CHOICES, default="vragen")
    la_bij_contant = models.BooleanField(
        default=True, help_text="De kassalade gaat vanzelf open bij contant afrekenen."
    )
    # Uitstraling per zaak (PLAN_KEUZELIJSTEN K5a, ADR-0025): een vaste kleurset (nooit een vrije
    # kleur), het bestaande logo aan of uit, en tegels met foto of alleen tekst.
    KLEURSET_CHOICES = [
        ("huisstijl", "Huisstijl van de zaak"),
        ("korenbruin", "Korenbruin"),
        ("kers", "Kers"),
        ("pistache", "Pistache"),
        ("zee", "Zee"),
    ]
    TEGELS_CHOICES = [("foto", "Met foto"), ("tekst", "Alleen tekst")]
    kleurset = models.CharField(max_length=20, choices=KLEURSET_CHOICES, default="huisstijl")
    logo_tonen = models.BooleanField(
        default=True, help_text="Het logo van de zaak staat linksboven in de kassa."
    )
    tegels = models.CharField(max_length=10, choices=TEGELS_CHOICES, default="foto")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Kassa-instellingen"
        verbose_name_plural = "Kassa-instellingen"

    def __str__(self) -> str:
        return f"Kassa-instellingen voor {self.tenant}"


class KassaTrustedDevice(models.Model):
    """Een apparaat dat één keer met het volledige wachtwoord vertrouwd is.

    Trust is **per-tenant**: het apparaat hoort bij de bakkerij, elke geldige
    pincode werkt erop. `user` is wie het toestel enrolde (attributie), niet de
    enige die het mag gebruiken. Alleen de **hash** van het device-token wordt
    opgeslagen; het ruwe token leeft in een HttpOnly/Secure-cookie (COMMIT_5).
    Een toestel wordt ingetrokken door `revoked_at` te zetten (noodknop), niet
    door de rij te verwijderen, zodat het logboek het kan navertellen.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="kassa_trusted_devices",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="kassa_trusted_devices",
        help_text="De medewerker die dit apparaat vertrouwde.",
    )
    device_token_hash = models.CharField(
        max_length=64,
        db_index=True,
        help_text="SHA-256 hash van het device-token; nooit het ruwe token.",
    )
    label = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Vrije naam voor het toestel (bijv. 'Balie-tablet').",
    )
    user_agent = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Korte user-agent-string ten tijde van vertrouwen.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Gezet zodra het toestel is ingetrokken; daarna niet meer vertrouwd.",
    )
    # Pincode-lockout per APPARAAT (besluit COMMIT_4): op een gedeelde tablet
    # hoort een foute pincode bij niemand, dus de teller leeft op het toestel,
    # niet op de medewerker. Na te veel fouten valt pin-login weg -> wachtwoord.
    failed_unlock_attempts = models.PositiveSmallIntegerField(
        default=0,
        help_text="Opeenvolgende foute pincode-pogingen op dit toestel.",
    )
    unlock_locked_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Pincode-ontgrendelen geblokkeerd tot dit moment na te veel fouten.",
    )
    # Pinterminal-keuze per APPARAAT (mollie-pinterminal COMMIT_6): meerdere
    # terminals per locatie, dus elk iPad onthoudt welke terminal het aanstuurt.
    # SET_NULL: een ontkoppelde/verwijderde terminal laat de keuze netjes leeglopen
    # (het toestel vraagt bij de volgende pin opnieuw "kies terminal").
    # De la waarin contant van dit toestel gaat (PLAN_KASLADES). Leeg = de standaardla.
    kaslade = models.ForeignKey(
        "kassa.Kaslade",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="toestellen",
    )
    selected_terminal = models.ForeignKey(
        "payments.MollieTerminal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="selected_by_devices",
        help_text="De pinterminal die dit toestel aanstuurt bij 'Pin'. Leeg = nog geen keuze.",
    )
    # Opstelling "1 scherm = 1 printer" (ADR-0024): alles van dit toestel naar deze printer,
    # klantbon en productiebonnen. Leeg = volg de printroutes van de zaak.
    # Keuzelijsten (ADR-0025): een balietoestel slaat lijsten met "niet aan de balie" over.
    # Standaard uit: een toestel vraagt alles, zodat er nooit keuzes wegvallen (productowner 28 nov, 1a).
    is_balie = models.BooleanField(
        default=False,
        help_text="Balietoestel: lijsten met 'niet aan de balie' worden overgeslagen.",
    )
    orders_tonen = models.BooleanField(
        default=False,
        help_text="Handheld: de Orders-tab tonen (PLAN_KASSA_HANDHELD C11). Tablet en balie altijd.",
    )
    alles_naar_printer = models.ForeignKey(
        "kassa.BonPrinter",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vaste_toestellen",
        help_text="Alles van dit toestel naar deze printer. Leeg = volg de printroutes.",
    )
    # Categorieën vooraan op dit toestel, in volgorde (slugs, hooguit vijf). Leeg = de vijf
    # best verkochte (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner 30 nov).
    snelle_categorieen = models.JSONField(
        default=list,
        blank=True,
        help_text="Slugs van de categorieën vooraan, in volgorde. Leeg = automatisch.",
    )

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "device_token_hash"]),
        ]

    def __str__(self) -> str:
        naam = self.label or "apparaat"
        staat = "ingetrokken" if self.revoked_at else "vertrouwd"
        return f"{naam} ({staat}) - {self.tenant}"

    @property
    def is_active(self) -> bool:
        """Een toestel is actief zolang het niet is ingetrokken."""
        return self.revoked_at is None


class HeldCart(models.Model):
    """Een opgeslagen kassa-mandje ("tafel"): een los kladje, GEEN order.

    De kassamedewerker parkeert het huidige mandje onder een vrij label (bijv.
    "Tafel 3"), server-gedeeld zodat het op elke kassa terugkomt. Het is bewust
    geen ``Order`` en levert geen omzet tot het wordt afgerekend (fail-closed,
    schone boekhouding); afrekenen loopt via ``checkout_counter_sale()``. De
    regels staan als snapshot in ``lines`` (JSON), niet als losse OrderLines.
    Resume-semantiek v1 = delete-on-resume: teruglaaden verwijdert het kladje
    (zie ``docs/features/kassa-tafel-opslaan.md``).
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="held_carts",
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="held_carts",
        help_text="De medewerker die dit mandje opsloeg.",
    )
    label = models.CharField(
        max_length=120,
        help_text="Vrij label voor het kladje (bijv. 'Tafel 3').",
    )
    lines = models.JSONField(
        default=list,
        help_text="Snapshot van de mandje-regels (geen losse OrderLines).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resumed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Audit-spoor: gezet zodra het kladje is teruggeladen.",
    )

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.label} ({len(self.lines)} regel(s)) - {self.tenant}"


class LostSale(models.Model):
    """Nee-verkopen per dag: er stond een klant die brood wilde, maar het was op.

    Dag-teller, geen product- of aantal-vraag (bewust frictieloos op de kassa): elke
    tik hoogt ``count`` van vandaag op, dus het aantal tikken = de omvang van de
    gemiste vraag. Voedt later de echte-vraag-reconstructie van de vraagvoorspeller
    (verkoop is een ondergrens van de vraag zodra we uitverkocht waren; censored demand).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="lost_sales",
    )
    date = models.DateField(
        db_index=True,
        help_text="De dag waarop er onvervulde vraag was (bak-/verkoopdag).",
    )
    count = models.PositiveIntegerField(
        default=0,
        help_text="Aantal keren dat 'uitverkocht' getikt is op deze dag.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "date"], name="uniq_lostsale_per_dag"),
        ]

    def __str__(self) -> str:
        return f"Uitverkocht {self.date}: {self.count}x - {self.tenant}"


class Leftover(models.Model):
    """Derving aan de toonbank: wat bleef er aan het eind van de dag over, per product.

    Ingevoerd via de dagafsluiting (A3). Dit is derving-oorzaak A (te veel gebakken);
    de bestaande ``production.StockCorrection`` is oorzaak B (voorraad-correctie). Beide
    voeden hetzelfde derving-beeld via ``kassa.services.derving`` (één beeld, twee bronnen).
    Voedt later ook de echte-vraag-reconstructie: over > 0 => niet uitverkocht =>
    vraag = gebakken - over.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="leftovers",
    )
    date = models.DateField(
        db_index=True,
        help_text="De dag waarop dit product overbleef (bak-/verkoopdag).",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="leftovers",
        help_text="Het product dat overbleef.",
    )
    aantal_over = models.PositiveIntegerField(
        default=0,
        help_text="Aantal stuks dat aan het eind van de dag overbleef (derving).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["tenant", "date"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "date", "product"], name="uniq_leftover_per_dag_product"
            ),
        ]

    def __str__(self) -> str:
        return f"Over {self.date} {self.product_id}: {self.aantal_over} - {self.tenant}"


class Table(models.Model):
    """Een tafel op de plattegrond van de zaak (horeca-prototype).

    De eigenaar "tekent" de zaal: elke tafel krijgt een naam en een plek op de
    vloer, in eenheden van het meetlint hierboven (het middelpunt van de tafel).

    ``current_order`` is de enige waarheid over bezet of vrij: staat er een
    bestelling aan de tafel, dan is hij bezet. Afrekenen zet het veld leeg.
    Anders dan ``HeldCart`` (een los kladje zonder omzet) hangt hier een echte
    ``Order`` aan, zodat bijbestellen, openstaand saldo en pinnen op het
    bestaande order-pad lopen.
    """

    SHAPE_CHOICES = [
        ("rond", "Rond"),
        ("vierkant", "Vierkant"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="tables",
    )
    naam = models.CharField(
        max_length=40,
        help_text="Wat de bediening zegt: 'Tafel 3', 'Terras 1', 'Bar'.",
    )
    pos_x = models.PositiveSmallIntegerField(
        default=FLOOR_WIDTH // 2,
        help_text="Middelpunt vanaf links, in vloer-eenheden (0 tot 1000).",
    )
    pos_y = models.PositiveSmallIntegerField(
        default=FLOOR_HEIGHT // 2,
        help_text="Middelpunt vanaf boven, in vloer-eenheden (0 tot 900).",
    )
    shape = models.CharField(
        max_length=10,
        choices=SHAPE_CHOICES,
        default="rond",
    )
    seats = models.PositiveSmallIntegerField(
        default=2,
        help_text="Aantal stoelen; alleen ter herkenning op het plan.",
    )
    color = models.CharField(
        max_length=7,
        blank=True,
        default="",
        choices=FLOOR_COLORS,
        help_text="Eigen kleur; leeg is de standaardkleur van een tafel.",
    )
    size_x = models.PositiveSmallIntegerField(
        default=TABLE_SIZE_DEFAULT,
        help_text="Breedte in vloer-eenheden (110 is ongeveer 90 cm).",
    )
    ruimte = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Ruimte waar de tafel staat, bijv. 'Salon' of 'Terras'; leeg is geen ruimte.",
    )
    size_y = models.PositiveSmallIntegerField(
        default=TABLE_SIZE_DEFAULT,
        help_text="Diepte in vloer-eenheden; anders dan de breedte geeft ovaal of langwerpig.",
    )
    current_order = models.ForeignKey(
        "orders.Order",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="De lopende bestelling aan deze tafel; leeg is vrij.",
    )
    is_balie = models.BooleanField(
        default=False,
        help_text="Tijdelijke rekening van een gesplitste toonbankverkoop; nooit op de plattegrond.",
    )
    last_order_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer er voor het laatst aan deze tafel besteld is. Eigen veld en "
            "niet de order-tijd, want die verspringt ook bij een statuswissel."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["naam"]
        indexes = [
            models.Index(fields=["tenant", "naam"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "naam"], name="uniq_tafel_naam_per_tenant"),
        ]

    def __str__(self) -> str:
        staat = "bezet" if self.current_order_id else "vrij"
        return f"{self.naam} ({staat}) - {self.tenant}"

    @property
    def is_bezet(self) -> bool:
        """Of er een lopende bestelling aan deze tafel hangt."""
        return self.current_order_id is not None


class FloorElement(models.Model):
    """Alles op de plattegrond dat geen tafel is: muren, deuren, inrichting.

    Eén model voor de hele bouwlaag, want elk element is met twee punten te
    beschrijven. Bij een **lijn** (muur, deur, raam, zonegrens) zijn dat begin en
    eind van het segment; bij een **blok** (toonbank, vitrine, plant, zonelabel)
    de linkerbovenhoek en de rechteronderhoek. Alle waarden staan in
    vloer-eenheden, hetzelfde meetlint als ``Table``.

    Deuren en ramen worden niet uit de muur geknipt in de data: ze liggen er
    bovenop en de tekenlaag maakt ter plekke een gat. Zo blijft een muur één
    ding, ook als je de deur later verschuift of weghaalt.
    """

    KIND_LIJN = ("muur", "deur", "raam", "zonegrens")
    KIND_CHOICES = [
        ("muur", "Muur"),
        ("deur", "Deur"),
        ("raam", "Raam"),
        ("zonegrens", "Zonegrens"),
        ("toonbank", "Toonbank"),
        ("vitrine", "IJsvitrine"),
        ("plant", "Plant"),
        ("zonelabel", "Zonelabel"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="floor_elements",
    )
    kind = models.CharField(max_length=12, choices=KIND_CHOICES)
    x1 = models.PositiveSmallIntegerField(help_text="Begin (of linksboven), in vloer-eenheden.")
    y1 = models.PositiveSmallIntegerField()
    x2 = models.PositiveSmallIntegerField(help_text="Eind (of rechtsonder), in vloer-eenheden.")
    y2 = models.PositiveSmallIntegerField()
    label = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Alleen voor een zonelabel: 'Binnen', 'Terras'.",
    )
    color = models.CharField(
        max_length=7,
        blank=True,
        default="",
        choices=FLOOR_COLORS,
        help_text="Eigen kleur; leeg is de standaardkleur van dat soort onderdeel.",
    )
    flip = models.BooleanField(
        default=False,
        help_text="Gespiegeld: bij een deur de kant waar hij naartoe opendraait.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["kind", "pk"]
        indexes = [
            models.Index(fields=["tenant", "kind"]),
        ]

    def __str__(self) -> str:
        return (
            f"{self.get_kind_display()} ({self.x1},{self.y1})-({self.x2},{self.y2}) - {self.tenant}"
        )

    @property
    def is_lijn(self) -> bool:
        """Of dit element een segment is (muur, deur, raam, zonegrens)."""
        return self.kind in self.KIND_LIJN

    @property
    def lengte_meter(self) -> float:
        """De lengte van een lijn-element in meters, op twee cijfers."""
        dx = float(self.x2) - float(self.x1)
        dy = float(self.y2) - float(self.y1)
        lengte: float = ((dx * dx + dy * dy) ** 0.5) / UNITS_PER_METER
        return round(lengte, 2)


# De vijftien coupures van de euro, van 500 euro tot 1 cent, als **hele centen**
# in een string-sleutel. Bewust geen kommagetallen: het oude Electron-appje
# rekende de la op in JavaScript-floats en daar sluipen afrondingsfouten in
# (0,05 + 0,05 + 0,05 is daar niet 0,15). Centen zijn hele getallen, dus een
# telling is exact optelbaar. De volgorde is die van de telling zelf: eerst de
# briefjes van groot naar klein, dan de munten. COMMIT_5 importeert deze naam
# letterlijk voor de formvelden, dus hij ligt vast.
COUPURE_SLEUTELS: tuple[str, ...] = (
    "50000",
    "20000",
    "10000",
    "5000",
    "2000",
    "1000",
    "500",
    "200",
    "100",
    "50",
    "20",
    "10",
    "5",
    "2",
    "1",
)


class Kastelling(models.Model):
    """Een telling van de kassalade, naast gelegd wat MadeFlow aan contant geld zag.

    Waarheids-contract: een opgeslagen telling is een **momentopname en is af**.
    Alle zeven bedragen (``totaal_geteld``, ``startbedrag``, ``bankafdracht``,
    ``restbedrag``, ``systeem_kasgeld``, ``verwacht_in_la``, ``verschil``) zijn
    bevroren Decimals; niets hier wordt ooit opnieuw afgeleid bij het tonen.

    Ook de ``meldgrens`` is bevroren, en om dezelfde reden. Wie een verschil
    beoordeelt, beoordeelt het tegen een norm; verandert de bakkerij die norm
    later in de instellingen, dan zou een afgesloten telling met terugwerkende
    kracht van kleur verschieten. De uitkomst bevriezen en de norm laten meebewegen
    is geen halve momentopname maar een misleidende.

    Waarom bevroren: ``systeem_kasgeld`` wordt gesommeerd over de voltooide
    balie-orders in het tijdvak, en orders kunnen daarna nog bewerkt, gesplitst
    of geannuleerd worden. Zou het scherm herberekenen, dan gaf een afgesloten
    telling met terugwerkende kracht een ander antwoord en was het verschil dat
    iemand die avond verklaarde de volgende week verdwenen. Zelfde reden en
    zelfde patroon als ``sourcing.MassabalansArchief``.

    ``geteld_op`` is de ketting-sleutel: het moment waarop de la geteld werd, en
    tegelijk de bovengrens van het tijdvak. De volgende telling meet vanaf dit
    moment, exclusief, tot haar eigen ``geteld_op``, inclusief. Daardoor telt
    een verkoop nooit in twee periodes en valt een late verkoop na het tellen
    vanzelf in de volgende telling. ``periode_start`` en ``periode_eind`` zijn
    puur het leesbare label boven dat tijdvak (weergave en PDF), nooit de
    rekengrens.

    De vier rekenregels staan in ``docs/features/kassatelling.md``; de service
    ``kassa/services/kastelling.py`` is de enige plek die ze uitvoert.
    Tenant-scoping zoals ``Leftover``: eigen tenant-FK plus ``TenantQuerySet``.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="kastellingen",
    )
    # De la die geteld is (PLAN_KASLADES). Leeg: een telling van vóór de lades, dus de standaardla.
    kaslade = models.ForeignKey(
        "kassa.Kaslade",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tellingen",
    )
    geteld_op = models.DateTimeField(
        help_text=(
            "Het moment van tellen. Ketting-sleutel en bovengrens van het tijdvak "
            "(inclusief); de vorige telling levert de ondergrens (exclusief)."
        ),
    )
    periode_start = models.DateField(
        help_text="Eerste dag van het tijdvak, alleen voor weergave en PDF.",
    )
    periode_eind = models.DateField(
        help_text="Laatste dag van het tijdvak, alleen voor weergave en PDF.",
    )
    coupures = models.JSONField(
        default=dict,
        help_text=(
            "Aantal per coupure, met de sleutels uit COUPURE_SLEUTELS (hele centen "
            'als string, bijvoorbeeld {"5000": 3} voor drie briefjes van 50 euro).'
        ),
    )
    totaal_geteld = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Wat er geteld in de la lag: de coupures maal hun waarde.",
    )
    startbedrag = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Wat er bij aanvang van het tijdvak in de la lag (restbedrag van de vorige telling).",
    )
    bankafdracht = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Wat er op het telmoment uit de la naar de bank ging.",
    )
    restbedrag = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Wat er na de afdracht in de la achterblijft; het startbedrag van de volgende telling.",
    )
    systeem_kasgeld = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Wat MadeFlow over het tijdvak aan contant geld zag binnenkomen, bevroren.",
    )
    verwacht_in_la = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="startbedrag plus systeem_kasgeld: wat er had moeten liggen.",
    )
    verschil = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text=(
            "totaal_geteld min verwacht_in_la. Positief is meer in de la dan verwacht, "
            "negatief is minder."
        ),
    )
    meldgrens = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("10.00"),
        help_text=(
            "De meldgrens die gold toen deze telling werd vastgelegd. Bevroren, net "
            "als de bedragen: anders kan niemand later nog zien of dit verschil "
            "destijds gemeld moest worden."
        ),
    )
    reden = models.TextField(
        blank=True,
        help_text="Toelichting bij het verschil; verplicht zodra het verschil boven de meldgrens komt.",
    )
    aangemaakt_door = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kastellingen",
        help_text="Wie de telling vastlegde; leeg als de gebruiker later verwijderd is.",
    )
    aangemaakt_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-geteld_op"]
        indexes = [
            models.Index(fields=["tenant", "geteld_op"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "geteld_op"], name="uniq_kastelling_per_telmoment"
            ),
        ]

    def __str__(self) -> str:
        return f"Kastelling {self.geteld_op:%d-%m-%Y %H:%M} ({self.verschil}) - {self.tenant}"


class ProductieSoort(models.Model):
    """Een soort productiebon per zaak: "Bar", "Keuken/coupes" (PLAN_BONPRINTERS, ADR-0024).

    Een product met een soort komt bij bijbestellen en afrekenen op de bon van die soort;
    welke printer(s) die bon krijgen, beslist de printroute (volgt in C2). Een product
    zonder soort komt op geen productiebon. De klantbon is geen productiesoort.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="productie_soorten",
    )
    naam = models.CharField(
        max_length=40,
        help_text="Kop op de bon en naam in de instellingen: 'Bar', 'Keuken/coupes'.",
    )
    volgorde = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["volgorde", "naam"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "naam"], name="uniq_productiesoort_naam_per_tenant"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.naam} - {self.tenant}"
