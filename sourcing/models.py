"""Modellen voor inkoop en SKAL/bio-traceerbaarheid.

Supplier (leverancier) + Levering/Leveringsregel (de pakbon-registratie), Voorraadtelling
en MassabalansArchief, plus Inkoopfactuur/InkoopfactuurRegel: de factuur die weken later
binnenkomt en de prijzen bij een levering brengt.
"""

from __future__ import annotations

import os
import uuid
from datetime import date

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, pgettext_lazy

from core.managers import TenantQuerySet
from core.models import Tenant
from core.storage import tenant_upload_path, tenant_upload_path_yearly
from core.validators import validate_pakbon_upload, validate_uploaded_image


class LeverdatumBron(models.TextChoices):
    """Waar de leverdatum van een gelezen bon vandaan komt (besluit productowner 23 nov 2026)."""

    BON = "bon", "Datum op de bon"
    FACTUURDATUM = "factuurdatum", "Factuurdatum"


class Supplier(models.Model):
    """Een leverancier van ingredienten, tenant-scoped.

    Voor SKAL/bio noteren we de naam en (optioneel) het Skal-/certificaatnummer.
    De geldigheid van het certificaat bewaken we (nog) niet - alleen noteren.
    De leverancier wordt straks gebruikt bij de pakbon-intake (Levering) en bij
    de leer-koppeling van pakbonregels naar ingredienten.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="suppliers",
    )
    name = models.CharField(max_length=200)
    openbare_naam = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text=(
            "Naam op de winkelpagina's (Boerderij Landgoud). Leeg = de gewone naam; die blijft "
            "voor inkoop en administratie."
        ),
    )
    skal_number = models.CharField(
        max_length=50,
        blank=True,
        help_text="Skal-/certificaatnummer van de leverancier (alleen noteren)",
    )
    is_active = models.BooleanField(default=True)
    # Openbaar profiel op de productpagina (docs/features/winkelpaginas.md).
    plaats = models.CharField(max_length=120, blank=True, default="")
    korte_tekst = models.TextField(
        blank=True, default="", help_text="Wie ze zijn, in eigen woorden."
    )
    bron_url = models.URLField(blank=True, default="", max_length=300)
    foto = models.ImageField(
        upload_to=tenant_upload_path("leveranciers/"),
        validators=[validate_uploaded_image],
        blank=True,
        null=True,
    )
    foto_maker = models.CharField(max_length=120, blank=True, default="")
    openbaar = models.BooleanField(
        default=False, help_text="Profiel tonen op de productpagina's van deze leverancier."
    )
    leverdatum_bron = models.CharField(
        max_length=20,
        choices=LeverdatumBron.choices,
        default=LeverdatumBron.BON,
        help_text=(
            "Welke datum op de bon de leverdatum is. Factuurdatum voor een leverancier die de "
            "besteldatum als leverdatum drukt en de factuur bij levering stuurt (Graanbroeders)."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("tenant", "name")]
        ordering = ["name"]
        indexes = [
            models.Index(fields=["tenant", "name"]),
        ]

    @property
    def publieke_naam(self) -> str:
        """De naam voor klanten: ``openbare_naam``, anders ``name``."""
        return self.openbare_naam.strip() or self.name

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        super().clean()
        if self.openbaar and self.foto and not self.foto_maker.strip():
            raise ValidationError(
                {"foto_maker": gettext("Noem wie de foto maakte voor je hem openbaar toont.")}
            )


def levering_foto_upload_to(instance: Levering, filename: str) -> str:
    """Onraadbaar, tenant-gescopt pad voor de pakbon-foto (het SKAL-bewijsstuk).

    Spiegelt ``recipe_import_upload_to``: media wordt zonder auth geserveerd, dus
    de originele (raadbare) naam mag het pad nooit bepalen.
    """
    ext = os.path.splitext(filename)[1].lower()
    tenant_id = getattr(instance, "tenant_id", None)
    tid = str(tenant_id) if tenant_id is not None else "shared"
    return os.path.join("tenants", tid, "leveringen", f"{uuid.uuid4().hex}{ext}")


def default_leveringsdatum() -> date:
    """Default leveringsdatum = vandaag (ontvangstdatum).

    Bewust via ``timezone.localdate()`` (runtime-lookup) en niet ``date.today()``,
    zodat ``FrozenTimeMixin`` het in tests kan bevriezen en het de project-conventie
    volgt (determinisme-guardrail).
    """
    return timezone.localdate()


def default_vandaag() -> date:
    """Default datum = vandaag (zelfde determinisme-conventie als ``default_leveringsdatum``)."""
    return timezone.localdate()


class LeveringStatus(models.TextChoices):
    """Levensloop van een levering: van foto-concept tot bevestigd."""

    CONCEPT = "concept", pgettext_lazy("leveringstatus", "Concept")
    BEVESTIGD = "bevestigd", gettext_lazy("Bevestigd")
    MISLUKT = "mislukt", gettext_lazy("Mislukt")
    GEANNULEERD = "annuleerd", gettext_lazy("Geannuleerd")


class LeveringBron(models.TextChoices):
    """Waar de levering vandaan komt: het bewijsspoor voor een SKAL-controle.

    ``PAKBON`` = gescand papier (er is een ``foto``), ``HAND`` = door de bakker zelf
    ingevoerd omdat de leverancier geen pakbon meegeeft, ``FACTUUR`` = ontstaan uit een
    factuurregel die geen levering had. De bron staat los van de ``foto``: bij een
    handmatige levering kan later alsnog een factuur als bewijsstuk komen.
    """

    PAKBON = "pakbon", "Pakbon gescand"
    HAND = "hand", "Met de hand"
    FACTUUR = "factuur", "Uit een factuur"


class PrijsSoort(models.TextChoices):
    """Wat de ``inkoopprijs`` op een leveringsregel betekent.

    Zonder soort is het getal betekenisloos (is 25 een stuksprijs, een kiloprijs of
    het regeltotaal?); leeg = onbekend/niet ingevuld (fail-closed).

    ``PER_STUK`` is de prijs per **binnenste** stuk: per ei, per liter-pak. Een doos van
    90 eieren a 0,58 is dus 1 x 90 x 0,58 = 52,20. ``PER_COLLI`` is de prijs per geleverde
    doos of zak (Roomboter 82,88 per doos van 10 kg). Alleen de bedrag-kolom op de bon
    maakt het verschil eenduidig; daarom leest de bon dat bedrag mee.
    """

    PER_STUK = "per_stuk", "Per stuk"
    PER_KG = "per_kg", "Per kg"
    PER_COLLI = "per_colli", "Per colli"
    REGEL_TOTAAL = "regel_totaal", "Regeltotaal"


class RegelSoort(models.TextChoices):
    """Wat voor regel dit is; alleen ``PRODUCT`` hoort in de match en de massabalans.

    Elke BD-Totaal-bon heeft regels die geen ingredient zijn (rolcontainer, veilingkrat,
    bezorgbijdrage). Die tellen wel mee in de rekencontrole van de bon, maar nooit als
    grondstof. Fail-closed default is ``PRODUCT``: liever een regel die de bakker ziet en
    controleert dan een regel die stil als kosten wegvalt.
    """

    PRODUCT = "product", "Product"
    KOSTEN = "kosten", "Kostenregel"
    EMBALLAGE = "emballage", "Emballage"
    NIET_GELEVERD = "niet_geleverd", "Niet geleverd"


class RegelControleStatus(models.TextChoices):
    """Uitkomst van de rekencontrole op een bonregel (zie ``services/pakbon_controle.py``).

    ``ONBEKEND`` is bewust niet groen: zonder prijs of bedrag valt er niets te controleren,
    en dat is geen goedkeuring.
    """

    GROEN = "groen", "Klopt"
    ROOD = "rood", "Klopt niet"
    ONBEKEND = "onbekend", "Niet te controleren"


class BonControleStatus(models.TextChoices):
    """Uitkomst van de rekencontrole op de hele bon; ``ONBEKEND`` = nog niet gecontroleerd."""

    ROND = "rond", "Rekent rond"
    ROOD = "rood", "Regels kloppen niet"
    SOM_WIJKT_AF = "som_wijkt_af", "Som wijkt af van het totaal"
    GEEN_TOTAAL = "geen_totaal", "Geen totaal op de bon"
    GEEN_PRIJZEN = "geen_prijzen", "Geen prijzen op de bon"
    ONBEKEND = "onbekend", "Nog niet gecontroleerd"


class Levering(models.Model):
    """Een binnengekomen levering (pakbon), tenant-scoped.

    De ``leveringsdatum`` is de spil voor de tijdvenster-koppeling en de
    massabalans. De ``foto`` is het SKAL-bewijsstuk (onraadbare filename). De
    regels staan in ``Leveringsregel``; AI-extractie, match en bevestiging volgen
    in latere commits.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="leveringen",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="leveringen",
        null=True,
        blank=True,
        help_text="Leverancier; mag leeg blijven tot bij de controle bevestigd.",
    )
    leveringsdatum = models.DateField(
        default=default_leveringsdatum,
        help_text="Ontvangstdatum - spil voor tijdvenster + massabalans (default vandaag).",
    )
    foto = models.FileField(
        upload_to=levering_foto_upload_to,
        validators=[validate_pakbon_upload],
        null=True,
        blank=True,
        help_text="Foto/scan van de pakbon - het SKAL-bewijsstuk (onraadbare opslagnaam).",
    )
    bron = models.CharField(
        max_length=10,
        choices=LeveringBron.choices,
        default=LeveringBron.PAKBON,
        help_text="Herkomst: gescande pakbon, met de hand ingevoerd, of uit een factuur.",
    )
    traceercode = models.CharField(
        max_length=100,
        blank=True,
        help_text="THT/lot/partijcode van de pakbon (optioneel; leveringsdatum volstaat).",
    )
    status = models.CharField(
        max_length=10,
        choices=LeveringStatus.choices,
        default=LeveringStatus.CONCEPT,
    )
    leesfout = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Foutmelding als de pakbon niet gelezen kon worden.",
    )
    controle_status = models.CharField(
        max_length=15,
        choices=BonControleStatus.choices,
        default=BonControleStatus.ONBEKEND,
        help_text="Uitkomst van de rekencontrole op de hele bon (afgeleid, herberekenbaar).",
    )
    controle_groen = models.PositiveIntegerField(
        default=0, help_text="Aantal regels dat volgens de rekencontrole klopt."
    )
    controle_rood = models.PositiveIntegerField(
        default=0, help_text="Aantal regels dat volgens de rekencontrole niet klopt."
    )
    controle_verschil = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Som van de regels min het bontotaal; null = geen totaal om tegen te leggen.",
    )
    totaalbedrag = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Eindtotaal zoals onderaan de bon staat; de controle op de som van de regels. "
            "null = de bon vermeldt geen totaal (dan valt er niets te controleren)."
        ),
    )
    ai_respons = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Wat het model letterlijk teruggaf bij de lezing (feedback-lus: de foutmaat "
            "per veld meten). null = nooit een antwoord gekregen. Nooit publiek."
        ),
    )
    prompt_versie = models.CharField(
        max_length=30,
        blank=True,
        default="",
        help_text="PROMPT_VERSION waarmee deze bon gelezen is (leeg = geen lezing gelukt).",
    )
    ai_model = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Model waarmee deze bon gelezen is (leeg = geen lezing gelukt).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-leveringsdatum", "-created_at"]
        indexes = [
            models.Index(fields=["tenant", "leveringsdatum"]),
        ]

    def __str__(self) -> str:
        supplier = self.supplier
        leverancier = supplier.name if supplier is not None else "onbekende leverancier"
        return f"Levering {leverancier} - {self.leveringsdatum}"


class Leveringsregel(models.Model):
    """Een regel op een pakbon: een ingredient + hoeveelheid.

    ``ingredient`` is leeg tot de match (latere commit) bevestigd is; ``ruwe_naam``
    bewaart wat er op de pakbon stond. ``is_organic`` is de bio-status van deze
    geleverde regel (zoals van de pakbon gelezen). Tenant-scoping loopt via de
    parent ``Levering`` (zelfde patroon als ``RecipeIngredient`` via ``Recipe``).
    """

    levering = models.ForeignKey(
        Levering,
        on_delete=models.CASCADE,
        related_name="regels",
    )
    ingredient = models.ForeignKey(
        "recipes.Ingredient",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="leveringsregels",
        help_text="Gekoppeld ingredient; leeg tot de match bevestigd is.",
    )
    ruwe_naam = models.CharField(max_length=200, help_text="Naam zoals op de pakbon.")
    hoeveelheid = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Hoeveelheid zoals op de pakbon (kan leeg/onleesbaar zijn - fail-closed).",
    )
    eenheid = models.CharField(
        max_length=20,
        blank=True,
        help_text="Eenheid (kg/g/l/stuks) zoals op de pakbon.",
    )
    is_organic = models.BooleanField(
        default=False,
        help_text="Bio-status van deze geleverde regel.",
    )
    inhoud_per_stuk = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text=(
            "Werk-/suggestiewaarde: inhoud van EEN stuk (AI-gok uit de naam of geleerd "
            "van de alias). Telt NOOIT zelf mee; pas bij bevestigen wordt netto_gewicht_g "
            "berekend. null = puur stuks / nog onbekend."
        ),
    )
    inhoud_eenheid = models.CharField(
        max_length=20,
        blank=True,
        help_text="Eenheid bij inhoud_per_stuk (kg/g/l/ml of leeg = puur stuks).",
    )
    stuks_per_colli = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text=(
            "De A in de 'AxB eenheid'-notatie op de bon (de 6 in '6x1 ltr'): hoeveel stuks "
            "er in een geleverde doos/zak zitten. null = niet vermeld en rekent als 1, "
            "nooit als 0."
        ),
    )
    netto_gewicht_g = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        help_text=(
            "Bevestigd canoniek nettogewicht in GRAMMEN voor de massabalans. "
            "null = onbevestigd/niet-meetbaar -> telt NIET mee (fail-closed)."
        ),
    )
    inkoopprijs = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Ingelezen inkoopprijs (leeg als de pakbon geen prijs vermeldt - fail-closed).",
    )
    prijs_soort = models.CharField(
        max_length=15,
        choices=PrijsSoort.choices,
        blank=True,
        help_text="Wat de inkoopprijs betekent (per stuk/per kg/regeltotaal); leeg = onbekend.",
    )
    prijs_incl_btw = models.BooleanField(
        default=False,
        help_text="Is de inkoopprijs incl. btw? Pakbonnen zijn doorgaans excl. (default False).",
    )
    bedrag = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Regelbedrag zoals in de bedrag-kolom van de bon staat. Dit maakt de prijs "
            "eenduidig (1 x 90 x 0,58 = 52,20) en is de basis van de rekencontrole. "
            "null = de bon vermeldt geen bedrag."
        ),
    )
    controle_status = models.CharField(
        max_length=10,
        choices=RegelControleStatus.choices,
        default=RegelControleStatus.ONBEKEND,
        help_text="Uitkomst van de rekencontrole op deze regel (afgeleid, herberekenbaar).",
    )
    netto_suggestie_g = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        help_text=(
            "Gewicht in GRAMMEN dat uit de rekencontrole volgt bij een gewogen partij "
            "(11 kg citroenen). Suggestie: telt nooit mee in de massabalans, dat blijft "
            "netto_gewicht_g dat de bakker bevestigt."
        ),
    )
    regel_soort = models.CharField(
        max_length=15,
        choices=RegelSoort.choices,
        default=RegelSoort.PRODUCT,
        help_text="Product, kostenregel, emballage of niet geleverd; alleen product matcht.",
    )
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "id"]

    def __str__(self) -> str:
        return f"{self.ruwe_naam} ({self.hoeveelheid} {self.eenheid})"


class SupplierIngredientAlias(models.Model):
    """Geleerde koppeling: een ruwe pakbon-naam van een leverancier -> een Ingredient.

    Zo hoeft de bakker dezelfde regel maar één keer te koppelen; de volgende levering
    van dezelfde leverancier matcht automatisch. Tenant-scoping loopt via de
    (tenant-scoped) ``Supplier``; de genormaliseerde naam is de sleutel.
    """

    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        related_name="ingredient_aliases",
    )
    ruwe_naam_norm = models.CharField(
        max_length=200,
        help_text="Genormaliseerde pakbon-naam (lowercase, zonder spaties) - de sleutel.",
    )
    ingredient = models.ForeignKey(
        "recipes.Ingredient",
        on_delete=models.CASCADE,
        related_name="supplier_aliases",
    )
    inhoud_per_stuk = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Geleerde inhoud per stuk voor dit leverancier-product (leeg = puur stuks).",
    )
    inhoud_eenheid = models.CharField(
        max_length=20,
        blank=True,
        help_text="Eenheid van de geleerde inhoud (kg/g/l/ml of leeg = puur stuks).",
    )
    is_organic = models.BooleanField(
        default=False,
        help_text=(
            "Geleerde bio-status voor dit leverancier-product (bv. Demeter dat de AI niet "
            "als bio leest). True = vink een nieuwe regel vóór op bio; False = niets geleerd."
        ),
    )
    laatste_prijs = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Laatst bevestigde prijs voor dit leverancier-product; de vergelijking voor de "
            "afwijkingswaarschuwing. null = nog nooit een prijs bevestigd."
        ),
    )
    laatste_prijs_soort = models.CharField(
        max_length=15,
        choices=PrijsSoort.choices,
        blank=True,
        help_text="Wat die laatste prijs betekende; vergelijken mag alleen binnen dezelfde soort.",
    )
    laatste_prijs_datum = models.DateField(
        null=True,
        blank=True,
        help_text="Leveringsdatum van die laatste prijs; een oudere bon overschrijft nooit.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("supplier", "ruwe_naam_norm")]
        ordering = ["ruwe_naam_norm"]

    def __str__(self) -> str:
        return f"{self.ruwe_naam_norm} -> ingredient {self.ingredient_id}"


class Voorraadtelling(models.Model):
    """Een fysieke voorraadtelling van een ingredient - het ijkpunt voor de massabalans.

    Het verbruik in de massabalans is *berekend* (recept x productie) en wijkt dus altijd
    af van de werkelijkheid (afval, testbaksels, weegtolerantie). Een periodieke telling is
    het meetpunt waartegen de berekende (verwachte) voorraad wordt afgezet:
    ``drift = geteld - verwacht``. Bewaard in GRAMMEN (canonieke basis, zoals de massabalans
    rekent) zodat telling en berekening in dezelfde eenheid staan. De tel-actie (invoer) +
    drift-marge volgen in C8b; hier is het puur het model dat de service uitleest.
    Tenant-scoping zoals Supplier/Levering (eigen tenant-FK + ``TenantQuerySet``).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="voorraadtellingen",
    )
    ingredient = models.ForeignKey(
        "recipes.Ingredient",
        on_delete=models.PROTECT,
        related_name="voorraadtellingen",
    )
    teldatum = models.DateField(
        default=default_vandaag,
        help_text="Datum van de telling (default vandaag) - het ijkpunt in de massabalans-periode.",
    )
    getelde_hoeveelheid = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        help_text="Getelde voorraad in GRAMMEN (canonieke basis, zoals de massabalans rekent).",
    )
    reden = models.TextField(
        blank=True,
        help_text="Vrije toelichting bij de telling/afwijking (optioneel - vrijwillig, zie C8b).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-teldatum", "-created_at"]
        indexes = [
            models.Index(fields=["tenant", "ingredient", "teldatum"]),
        ]

    def __str__(self) -> str:
        return f"Telling {self.ingredient_id} - {self.getelde_hoeveelheid} g ({self.teldatum})"


class MassabalansArchief(models.Model):
    """Een bevroren massabalans over een periode - de SKAL-bewaarplicht-momentopname.

    De massabalans is normaal volledig *live-afgeleid* (``compute_massabalans`` herberekent
    elke keer), dus een afgelopen periode schuift mee zodra orders later bewerkt/geannuleerd
    worden. Dit model bevriest de cijfers op exportmoment: ``data`` houdt de berekende
    ``MassabalansRegel``-lijst (Decimals als string, Decimal-veilig), ``pdf_file`` het bevroren
    PDF-bewijsstuk. **Append-only en onveranderlijk**: her-archiveren maakt een nieuwe rij (geen
    unique-constraint), bestaande rijen worden nooit overschreven of verwijderd. De service leest
    bij weergave uit ``data`` en herberekent nooit. Tenant-scoping zoals de andere sourcing-modellen
    (eigen tenant-FK + ``TenantQuerySet``). Service/cron/UI volgen in latere commits.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.PROTECT,
        related_name="massabalans_archieven",
    )
    periode_start = models.DateField(
        help_text="Begin van de gearchiveerde periode (inclusief).",
    )
    periode_end = models.DateField(
        help_text="Einde van de gearchiveerde periode (inclusief).",
    )
    periode_label = models.CharField(
        max_length=100,
        help_text="Leesbaar periode-label, bv. 'mei 2026'.",
    )
    gegenereerd_at = models.DateTimeField(
        help_text=(
            "Exportmoment. Bewust geen auto_now_add: de service zet dit via timezone.now() "
            "zodat tests met FrozenTimeMixin deterministisch zijn."
        ),
    )
    pdf_file = models.FileField(
        upload_to=tenant_upload_path_yearly("massabalans/pdf/"),
        blank=True,
        null=True,
        help_text="Bevroren massabalans-PDF (onraadbare UUID-filename, achter auth geserveerd).",
    )
    data = models.JSONField(
        default=list,
        help_text="Bevroren MassabalansRegel-lijst; Decimals als string (Decimal-veilig).",
    )

    class Meta:
        ordering = ["-gegenereerd_at"]

    def __str__(self) -> str:
        return f"Massabalans-archief {self.periode_label} ({self.gegenereerd_at:%Y-%m-%d})"


def inkoopfactuur_bestand_upload_to(instance: Inkoopfactuur, filename: str) -> str:
    """Onraadbaar, tenant-gescopt pad voor het factuurbestand.

    Zelfde reden als bij de pakbon-foto: media wordt zonder auth geserveerd, en een
    inkoopfactuur bevat prijsafspraken die niemand mag kunnen raden.
    """
    ext = os.path.splitext(filename)[1].lower()
    tenant_id = getattr(instance, "tenant_id", None)
    tid = str(tenant_id) if tenant_id is not None else "shared"
    return os.path.join("tenants", tid, "inkoopfacturen", f"{uuid.uuid4().hex}{ext}")


class FactuurStatus(models.TextChoices):
    """Levensloop van een inkoopfactuur: van gelezen bestand tot verwerkte prijzen."""

    CONCEPT = "concept", gettext_lazy("Te controleren")
    VERWERKT = "verwerkt", gettext_lazy("Verwerkt")
    MISLUKT = "mislukt", gettext_lazy("Mislukt")


class Inkoopfactuur(models.Model):
    """Een inkoopfactuur van een leverancier, tenant-scoped.

    Komt weken na de levering binnen en brengt twee dingen: de prijzen, en een controle
    op de eigen invoer (telt de som van de gekoppelde regels op tot het factuurtotaal?).
    Het bestand is het bewijsstuk, ook bij een levering die met de hand is ingevoerd.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="inkoopfacturen",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="inkoopfacturen",
        null=True,
        blank=True,
        help_text="Leverancier; mag leeg blijven tot de factuur gelezen is.",
    )
    factuurdatum = models.DateField(
        default=default_leveringsdatum,
        help_text="Datum op de factuur - het venster waarin de leveringen gezocht worden.",
    )
    factuurnummer = models.CharField(max_length=100, blank=True)
    bestand = models.FileField(
        upload_to=inkoopfactuur_bestand_upload_to,
        validators=[validate_pakbon_upload],
        null=True,
        blank=True,
        help_text="De factuur zelf (foto of PDF), onraadbare opslagnaam.",
    )
    totaal = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Het gelezen factuurtotaal; leeg als het niet te lezen was.",
    )
    totaal_incl_btw = models.BooleanField(
        default=True,
        help_text="Of het totaal inclusief btw is (zoals op de meeste facturen).",
    )
    status = models.CharField(
        max_length=10,
        choices=FactuurStatus.choices,
        default=FactuurStatus.CONCEPT,
    )
    leesfout = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-factuurdatum", "-created_at"]
        indexes = [
            models.Index(fields=["tenant", "factuurdatum"]),
        ]

    def __str__(self) -> str:
        supplier = self.supplier
        leverancier = supplier.name if supplier is not None else "onbekende leverancier"
        return f"Factuur {leverancier} - {self.factuurdatum}"


class InkoopfactuurRegel(models.Model):
    """Een regel op de factuur, eventueel gekoppeld aan een leveringsregel.

    De koppeling is de brug waarlangs de prijs bij de levering komt. Blijft ze leeg, dan
    staat er iets op de factuur waarvoor geen levering is vastgelegd: precies het gat dat
    het afstemscherm zichtbaar maakt.
    """

    factuur = models.ForeignKey(
        Inkoopfactuur,
        on_delete=models.CASCADE,
        related_name="regels",
    )
    leveringsregel = models.OneToOneField(
        Leveringsregel,
        on_delete=models.SET_NULL,
        related_name="factuurregel",
        null=True,
        blank=True,
        help_text="De leveringsregel waar deze factuurregel bij hoort (leeg = geen levering).",
    )
    ruwe_naam = models.CharField(max_length=200, help_text="Naam zoals op de factuur.")
    hoeveelheid = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        null=True,
        blank=True,
    )
    eenheid = models.CharField(max_length=20, blank=True, default="")
    prijs = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="De prijs op de regel; leeg als de factuur er geen vermeldt.",
    )
    prijs_soort = models.CharField(
        max_length=15,
        choices=PrijsSoort.choices,
        blank=True,
        default="",
    )
    prijs_incl_btw = models.BooleanField(default=False)
    leverdatum = models.DateField(
        null=True,
        blank=True,
        help_text="Leverdatum die op de regel staat; leeg als de factuur er geen noemt.",
    )
    display_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["display_order", "pk"]
        indexes = [
            models.Index(fields=["factuur", "display_order"]),
        ]

    def __str__(self) -> str:
        return f"{self.ruwe_naam} ({self.factuur_id})"


# Los bestand vanwege het bestandsbudget; hier geimporteerd zodat Django het model vindt.
from sourcing.models_analyse import Analyse, AnalyseWaarde  # noqa: E402,F401
from sourcing.models_certificaat import BioCertificaat  # noqa: E402,F401
from sourcing.models_profiel import LeverancierFeit  # noqa: E402,F401
