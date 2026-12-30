"""Modellen van de agent-ingang (ADR-0018, docs/features/agent-ingang.md)."""

from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext as _

from core.managers import TenantQuerySet

MAX_LOOPTIJD = timedelta(days=90)
# Een inkoopsleutel draait onbewaakt zonder TOTP, dus korter (ADR-0019 Regel 8, V-I6).
MAX_LOOPTIJD_INKOOP = timedelta(days=30)


class AgentScope(models.TextChoices):
    """Gesloten lijst van rechten voor een agent-sleutel."""

    BESTELLINGEN_LEZEN = "bestellingen.lezen", "Bestellingen bekijken"
    BESTELLINGEN_REGELS = "bestellingen.regels", "Regels toevoegen en aantallen wijzigen"
    CAPACITEIT_OVERRULEN = "capaciteit.overrulen", "Een volle dag toch vullen"
    BEHEER = "beheer", "Alles behalve de rode lijst (dagelijks ontgrendelen)"
    INKOOP_LEZEN = "inkoop.lezen", "Leveringen en inkoop bekijken"
    INKOOP_SCHRIJVEN = "inkoop.schrijven", "Bonnen invoeren en leveringen bevestigen"
    BOEKINGSDAG_DICHT = "boekingsdag.dichtzetten", "Boekingsdagen bekijken en dichtzetten (website)"


# Een sleutel met een inkoopscope heeft alleen inkoopscopes (ADR-0019 Regel 8).
INKOOP_SCOPES = frozenset({AgentScope.INKOOP_LEZEN.value, AgentScope.INKOOP_SCHRIJVEN.value})
# Een websitesleutel (boekingsdagen dichtzetten) heeft geen enkel ander recht.
BOEKINGSDAG_APART = "Een websitesleutel kan geen andere rechten hebben; maak een aparte sleutel."


class AgentToken(models.Model):
    """Intrekbare sleutel waarmee een AI-assistent de agent-ingang van één tenant gebruikt.

    Alleen de SHA-256-hash van het geheim wordt bewaard. De principal is de sleutel zelf,
    niet de maker: ``uitgegeven_door`` staat alleen in de audit en moet bij elke aanroep nog
    actieve owner zijn (ADR-0018 Regel 2). Intrekken zet ``revoked_at``; de rij blijft
    bewaard. Een label is uniek per tenant zolang de sleutel niet is ingetrokken.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="agent_tokens")
    uitgegeven_door = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uitgegeven_agent_tokens",
        help_text="De owner die de sleutel maakte; zonder maker werkt de sleutel niet.",
    )
    label = models.CharField(
        max_length=80, help_text="Herkenbare naam, bijvoorbeeld 'Claude op laptop'."
    )
    token_hash = models.CharField(
        max_length=64, unique=True, help_text="SHA-256-hash van het geheim; nooit het geheim zelf."
    )
    prefix = models.CharField(
        max_length=12, help_text="Begin van het geheim, alleen om te herkennen."
    )
    scopes = models.JSONField(default=list, help_text="Lijst van AgentScope-waarden.")
    boekingsproduct = models.ForeignKey(
        "products.Product",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Alleen voor een websitesleutel: het ene boekingsproduct dat hij mag dichtzetten.",
    )
    verloopt_op = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    gepauzeerd_op = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Op pauze na een alarm (ADR-0019); werkt niet tot vrijgeven.",
    )
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "token_hash", "revoked_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "label"],
                condition=models.Q(revoked_at__isnull=True),
                name="api_agenttoken_actief_label_uniek",
            ),
        ]

    def clean(self) -> None:
        geldig = set(AgentScope.values)
        if not isinstance(self.scopes, list) or not self.scopes:
            raise ValidationError({"scopes": _("Kies minstens één recht.")})
        if any(s not in geldig for s in self.scopes) or len(set(self.scopes)) != len(self.scopes):
            raise ValidationError({"scopes": _("Onbekend of dubbel recht.")})
        if (
            AgentScope.CAPACITEIT_OVERRULEN in self.scopes
            and AgentScope.BESTELLINGEN_REGELS not in self.scopes
        ):
            raise ValidationError({"scopes": _("Overrulen kan alleen samen met regels aanpassen.")})
        inkoop = bool(INKOOP_SCOPES.intersection(self.scopes))
        if inkoop:
            self._clean_inkoop()
        self._clean_boekingsproduct()
        start = self.created_at or timezone.now()
        if self.verloopt_op is None or self.verloopt_op > start + MAX_LOOPTIJD:
            raise ValidationError({"verloopt_op": _("Een sleutel verloopt na hooguit 90 dagen.")})
        if inkoop and self.verloopt_op > start + MAX_LOOPTIJD_INKOOP:
            raise ValidationError(
                {"verloopt_op": "Een inkoopsleutel verloopt na hooguit 30 dagen."}
            )
        if self.verloopt_op <= start:
            raise ValidationError({"verloopt_op": _("De vervaldatum moet in de toekomst liggen.")})

    def _clean_inkoop(self) -> None:
        """Inkoop is een aparte sleutel: geen beheer of bestellingen erbij (V-I6)."""
        if not INKOOP_SCOPES.issuperset(self.scopes):
            raise ValidationError(
                {
                    "scopes": "Een inkoopsleutel kan geen andere rechten hebben; maak een aparte sleutel."
                }
            )
        if (
            AgentScope.INKOOP_SCHRIJVEN in self.scopes
            and AgentScope.INKOOP_LEZEN not in self.scopes
        ):
            raise ValidationError(
                {"scopes": "Inkoop invoeren kan alleen samen met inkoop bekijken."}
            )

    def _clean_boekingsproduct(self) -> None:
        """Websitesleutel: staat alleen en hoort bij precies één boekingsproduct van de eigen tenant."""
        website = AgentScope.BOEKINGSDAG_DICHT in self.scopes
        if website and len(self.scopes) > 1:
            raise ValidationError({"scopes": BOEKINGSDAG_APART})
        if not website:
            if self.boekingsproduct_id is not None:
                raise ValidationError(
                    {"boekingsproduct": "Alleen een websitesleutel heeft een boekingsproduct."}
                )
            return
        product = self.boekingsproduct
        if product is None:
            raise ValidationError(
                {"boekingsproduct": "Kies het boekingsproduct van deze websitesleutel."}
            )
        if (
            product.tenant_id != self.tenant_id
            or product.is_archived
            or not product.boeking_effectief
        ):
            raise ValidationError(
                {"boekingsproduct": "Dit is geen boekingsproduct van deze bakkerij."}
            )

    def is_bruikbaar(self, nu: datetime) -> bool:
        """Niet ingetrokken, niet gepauzeerd en niet verlopen; de makercontrole doet de service."""
        return self.revoked_at is None and self.gepauzeerd_op is None and self.verloopt_op > nu

    def heeft_scope(self, scope: str) -> bool:
        return scope in (self.scopes or [])

    def __str__(self) -> str:
        state = "ingetrokken" if self.revoked_at else "actief"
        return f"AgentToken {self.label} ({state})"

    def __repr__(self) -> str:
        return f"<AgentToken id={self.pk!r} tenant_id={self.tenant_id!r} prefix={self.prefix!r}>"


class AgentCallLog(models.Model):
    """Eén regel per agent-aanroep, zonder vrije tekst (ADR-0018 Regel 6).

    Alleen ids van geraakte objecten; geen zoektermen, klanttekst of request-body. Wordt na
    180 dagen opgeruimd door ``agent_oproeplog_opruimen``.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    token = models.ForeignKey(AgentToken, on_delete=models.SET_NULL, null=True, related_name="+")
    tool = models.CharField(max_length=60)
    status_code = models.PositiveSmallIntegerField()
    duur_ms = models.PositiveIntegerField()
    ids = models.JSONField(default=list)
    ip = models.GenericIPAddressField(null=True, blank=True)
    tijd = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-tijd"]
        indexes = [models.Index(fields=["tenant", "tijd"]), models.Index(fields=["tijd"])]

    def __str__(self) -> str:
        return f"AgentCallLog {self.tool} {self.status_code}"


class AgentVoorstel(models.Model):
    """Een wijziging die een AI-assistent voorstelt en die pas met ``voer_uit`` doorgaat (D7).

    Eenmalig (``gebruikt_op``), 10 minuten geldig, gebonden aan de sleutel en aan een
    versiehash van de bestelling. ``wijziging`` bevat alleen ids en aantallen.
    """

    class Soort(models.TextChoices):
        REGEL_TOEVOEGEN = "regel_toevoegen", "Regel toevoegen"
        AANTAL_WIJZIGEN = "aantal_wijzigen", "Aantal wijzigen"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    token = models.ForeignKey(AgentToken, on_delete=models.CASCADE, related_name="voorstellen")
    order = models.ForeignKey("orders.Order", on_delete=models.CASCADE, related_name="+")
    soort = models.CharField(max_length=20, choices=Soort.choices)
    wijziging = models.JSONField()
    versie = models.CharField(max_length=64)
    overrulen = models.BooleanField(default=False)
    reden = models.CharField(max_length=200, blank=True)
    verloopt_op = models.DateTimeField()
    gebruikt_op = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"AgentVoorstel {self.pk} {self.soort}"


class AgentLogboek(models.Model):
    """Beveiligd logboek van elke actie via een brede sleutel (ADR-0019 Regel 6).

    Alleen toevoegen: de app-rol heeft op deze tabel alleen ``SELECT, INSERT``
    (``core.services.db_rol.ALLEEN_TOEVOEGEN_TABELLEN``) en een trigger weigert ``UPDATE``,
    ``DELETE`` en ``TRUNCATE``. Per tenant een hashketen zonder gaten (``api.services.agent_logboek``).
    Bewust geen foreign keys naar sleutel, maker of andere regels: een ``SET NULL`` of ``CASCADE``
    zou een ``UPDATE`` of ``DELETE`` op het logboek betekenen. Nooit geheimen, TOTP-codes,
    telefoonnummers of mailadressen.
    """

    class Uitkomst(models.TextChoices):
        GELUKT = "gelukt", "Gelukt"
        GEWEIGERD = "geweigerd", "Geweigerd"
        RODE_LIJST = "rode_lijst", "Geweigerd: rode lijst"
        FOUT = "fout", "Fout"
        VOORGESTELD = "voorgesteld", "Voorgesteld"
        INFO = "info", "Gebeurtenis"

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.PROTECT, related_name="+")
    volgnummer = models.PositiveBigIntegerField()
    tijd = models.DateTimeField()
    sleutel_id = models.PositiveIntegerField(null=True, blank=True)
    sleutel_label = models.CharField(max_length=80, blank=True)
    maker_id = models.PositiveIntegerField(null=True, blank=True)
    ontgrendel_id = models.PositiveIntegerField(null=True, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True)
    tool = models.CharField(max_length=60)
    domein = models.CharField(max_length=40)
    object_type = models.CharField(max_length=60, blank=True)
    object_id = models.CharField(max_length=40, blank=True)
    voor = models.JSONField(null=True, blank=True)
    na = models.JSONField(null=True, blank=True)
    uitkomst = models.CharField(max_length=20, choices=Uitkomst.choices)
    voorstel_id = models.PositiveIntegerField(null=True, blank=True)
    terugzetting_van = models.PositiveBigIntegerField(
        null=True, blank=True, help_text="Volgnummer van de regel die hiermee is teruggezet."
    )
    vorige_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64)

    class Meta:
        ordering = ["-volgnummer"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "volgnummer"], name="api_agentlogboek_volgnummer_uniek"
            ),
        ]
        indexes = [models.Index(fields=["tenant", "object_type", "object_id"])]

    def __str__(self) -> str:
        return f"AgentLogboek {self.tenant_id}#{self.volgnummer} {self.tool} {self.uitkomst}"


class AgentLogboekIP(models.Model):
    """Ruw IP-adres bij een logboekregel; na 180 dagen gewist (privacy-afspraak).

    Het logboek zelf bewaart alleen ``ip_hash``, zodat wissen de keten niet breekt.
    """

    logboek_volgnummer = models.PositiveBigIntegerField()
    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    ip = models.GenericIPAddressField()
    tijd = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["tijd"])]

    def __str__(self) -> str:
        return f"AgentLogboekIP {self.tenant_id}#{self.logboek_volgnummer}"


class AgentLogboekAnker(models.Model):
    """Nachtelijk anker van de logboekketen per tenant (ADR-0019 Regel 6, laag 3).

    Alleen toevoegen, net als het logboek. Het anker gaat ook per mail naar
    ``AgentInstelling.anker_ontvanger`` en zit in de versleutelde offsite-dump.
    """

    tenant = models.ForeignKey("core.Tenant", on_delete=models.PROTECT, related_name="+")
    datum = models.DateField()
    volgnummer = models.PositiveBigIntegerField()
    hash = models.CharField(max_length=64)
    aangemaakt = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-datum"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "datum"], name="api_logboekanker_dag_uniek"),
        ]

    def __str__(self) -> str:
        return f"AgentLogboekAnker {self.tenant_id} {self.datum} #{self.volgnummer}"


class AgentInstelling(models.Model):
    """Instellingen van de agent-ingang per tenant (ADR-0019); los van ``Tenant`` gehouden."""

    tenant = models.OneToOneField(
        "core.Tenant", on_delete=models.CASCADE, related_name="agent_instelling"
    )
    anker_ontvanger = models.EmailField(
        blank=True,
        help_text=(
            "Ontvanger van het nachtelijke controlegetal en van alarmen. Leeg = geen anker-mail; "
            "alarmen gaan dan naar alle eigenaren."
        ),
    )

    mail_groet = models.TextField(
        blank=True,
        max_length=300,
        help_text=(
            "Slot onder een mail die een AI-assistent namens de bakkerij aan een klant stuurt, "
            "bijvoorbeeld 'Warme groet,\nSam'. Leeg = 'Groet,' en de naam van de bakkerij."
        ),
    )

    def __str__(self) -> str:
        return f"AgentInstelling {self.tenant_id}"


def anker_ontvanger(tenant_id: int) -> str:
    """Ingestelde anker-ontvanger van een tenant, of leeg."""
    return (
        AgentInstelling.objects.filter(tenant_id=tenant_id)
        .values_list("anker_ontvanger", flat=True)
        .first()
        or ""
    )


class AgentOntgrendeling(models.Model):
    """Een periode waarin een sleutel met scope ``beheer`` werkt (ADR-0019 Regel 3).

    Ontstaat na een geldige TOTP-code van het device van de maker; geldt tot 04:00 de volgende
    ochtend en hooguit 20 uur. ``klanttekst_gelezen_op`` voedt de klanttekst-rem (Regel 5).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    token = models.ForeignKey(AgentToken, on_delete=models.CASCADE, related_name="ontgrendelingen")
    van = models.DateTimeField()
    tot = models.DateTimeField()
    ip_hash = models.CharField(max_length=64, blank=True)
    klanttekst_gelezen_op = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-van"]
        indexes = [models.Index(fields=["token", "tot"])]

    def __str__(self) -> str:
        return f"AgentOntgrendeling {self.token_id} tot {self.tot:%Y-%m-%d %H:%M}"


class AgentBeheerVoorstel(models.Model):
    """Voorstel voor een brede actie die bevestiging vraagt (ADR-0019 Regel 4 en 5).

    Oranje-plus-acties en alles binnen de klanttekst-rem. Eenmalig, 10 minuten geldig, gebonden
    aan de sleutel en aan een versie (hash van de toestand ervoor). ``params`` zijn de invoer van
    de tool; uitvoeren bereidt de actie opnieuw voor en vergelijkt de versie.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    token = models.ForeignKey(AgentToken, on_delete=models.CASCADE, related_name="+")
    tool = models.CharField(max_length=60)
    params = models.JSONField()
    versie = models.CharField(max_length=64)
    reden = models.CharField(max_length=40, help_text="oranje_plus of klanttekst_rem")
    verloopt_op = models.DateTimeField()
    gebruikt_op = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"AgentBeheerVoorstel {self.pk} {self.tool}"
