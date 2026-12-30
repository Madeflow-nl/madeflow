"""Schakelaars per bakkerij: onderdelen die standaard uit staan.

Abstracte basis van ``Tenant``. De velden staan in dezelfde tabel (``core_tenant``);
dit bestand bestaat alleen om ``tenant.py`` onder de regelgrens te houden. Wat elke
schakelaar doet en hoe je hem omzet: docs/features/optionele-onderdelen.md.
"""

from __future__ import annotations

from django.core.validators import MinValueValidator
from django.db import models


class TenantSchakelaars(models.Model):
    """Aan/uit per bakkerij voor optionele onderdelen. Uit = het onderdeel bestaat niet."""

    class Meta:
        abstract = True

    # === Livegang ===
    live_sinds = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Datum waarop de klant echt met MadeFlow werkt (bestellingen of kassa). Leeg = "
            "nog in inrichting. Op customers geldt de wachttijd na canary pas zodra een "
            "actieve klant hier een datum heeft (docs/runbooks/customers-server.md)."
        ),
    )

    # === Boekhoudkoppeling ===
    accounting_enabled = models.BooleanField(
        default=False,
        help_text="MadeFlow feature gate: bakker mag boekhoudkoppeling gebruiken. Zet aan via Django admin bij afname.",
    )

    # === Vraagvoorspeller ===
    forecasting_enabled = models.BooleanField(
        default=False,
        help_text="MadeFlow feature gate: vraagvoorspeller. Zet aan via Django admin bij afname.",
    )

    # === Offline lezen (backoffice) ===
    offline_lezen_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: backoffice offline lezen. Aan = de browser bewaart "
            "bestellingen en bakplanning, zodat ze leesbaar blijven als internet of de "
            "server wegvalt. Wijzigen kan offline niet. Uit = de opgeslagen kopie wordt "
            "bij het volgende bezoek gewist. Zie docs/features/backoffice-offline-lezen.md."
        ),
    )

    offline_kassa_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: kassa offline afrekenen. Aan = valt de verbinding "
            "weg, dan bewaart de kassa contant- en pin-zonder-terminal-verkopen op het "
            "apparaat en stuurt ze door zodra MadeFlow weer bereikbaar is. "
            "Zie docs/features/kassa-offline-afrekenen.md."
        ),
    )

    # === Website-thema ===
    website_theme_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: het nieuwe website-thema voor de tenant-site. "
            "Uit = de bestaande webshop-opmaak. Aan = het thema in de kleuren van "
            "deze bakkerij. Per tenant aanzetten, zodat een bestaande site niet "
            "ongevraagd van uiterlijk verandert. Zie docs/features/website-thema.md."
        ),
    )

    # db_default: ook een oud model halverwege een migratie (of een migratietest) kan geen lege
    # waarde invoegen; Postgres weigerde dat zonder standaardwaarde in de database.
    website_zonder_bestelknop = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Voor een zaak waar gasten niet online bestellen (ijssalon, lunchroom): de knop "
            "Bestellen in de kop van het website-thema valt weg. De winkel zelf blijft bestaan. "
            "Uit = de knop staat er, zoals bij elke bakkerij. Zie docs/features/website-thema.md."
        ),
    )

    # === Lokale apparaten (ovenscherm, pakbonprinter) ===
    oven_screen_enabled = models.BooleanField(
        default=False,
        help_text="Koppeling voor een ovenscherm bij de ovens: het apparaat leest de weekplanning en meldt afgeronde bakken. Uit = de koppeling bestaat niet voor deze bakkerij en er kan geen apparaat worden aangemeld. Zie docs/features/optionele-onderdelen.md.",
    )
    pakbon_print_enabled = models.BooleanField(
        default=False,
        help_text="Koppeling voor een print-agent die pakbonnen en productielijsten automatisch afdrukt op een printer in de bakkerij. Uit = de koppeling bestaat niet voor deze bakkerij en er kan geen agent worden aangemeld. Zie docs/features/optionele-onderdelen.md.",
    )

    # === Automatische deegcap (deegpot) ===
    dough_pool_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: automatische deegcap. De bakker stelt kilo's per "
            "basisdeeg in en de webshop verdeelt die over de producten. "
            "Zet aan via Django admin bij afname."
        ),
    )

    # === Automatische incasso (vaste bestellingen) ===
    direct_debit_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: automatische incasso op vaste bestellingen. "
            "De klant machtigt via de eerste iDEAL-betaling; daarna wordt de "
            "maandfactuur automatisch afgeschreven. Zet aan via Django admin bij afname."
        ),
    )

    welcome_screen_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: eigen welkomstscherm na het aanmaken van een "
            "webshop-account, met de bakker aan het woord en de bestelherinnering direct "
            "instelbaar. Vervangt de welkomstmail voor wie zich zonder bestelling aanmeldt, en "
            "toont de maandbericht-keuze op het gegevensscherm. De teksten stelt de bakkerij in "
            "via Instellingen, tab Teksten, kaart 'De bakker'; zet aan via Django admin."
        ),
    )

    # === Factuurroute (PLAN_KASSA_GEMENGD_BETALEN COMMIT_8/9) ===
    factuurroute_aan = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Omzet één keer: een factuur op een betaalde verkoop is een kopiebon via de "
            "dagomzet, met een min-regel bij een credit. Zet aan via Django admin."
        ),
    )
    factuur_betalen_aan = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Factuur betalen aan de kassa: tabblad Orders › Facturen, contant of pin op een "
            "open factuur, met een ontvangst in het pakket. Optie, staat standaard uit; zet "
            "aan via Django admin."
        ),
    )

    # === Bitcoin (BTCPay) ===
    bitcoin_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: bitcoin als betaalmethode via BTCPay. "
            "Zet aan via Django admin bij afname."
        ),
    )
    # === Actiecodes (webshop) ===
    promo_codes_enabled = models.BooleanField(
        default=False,
        help_text=(
            "MadeFlow feature gate: actiecodes in de webshop (vanaf een bedrag een "
            "product cadeau). Zet aan via Django admin bij afname."
        ),
    )
    # === Cadeaubonnen (kassa en webshop) ===
    gift_vouchers_enabled = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Cadeaubonnen met code en saldo: verkopen en inwisselen aan de kassa. De eigenaar "
            "zet dit aan in Instellingen; kan niet bij een Moneybird-koppeling. "
            "Zie docs/features/kassa-cadeaubon.md."
        ),
    )
    gift_vouchers_in_use = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Cadeaubonnen zijn ooit aangezet. Blijft aan als de eigenaar ze uitzet: verkopen en "
            "inwisselen stopt dan, maar terugzetten op de bon en laten vervallen bij een retour "
            "moeten blijven werken. Wordt alleen door het systeem gezet."
        ),
    )
    gift_voucher_valid_months = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(24)],
        help_text=(
            "Geldigheid van een nieuwe cadeaubon in maanden, minimaal 24. Leeg = geldig tot "
            "het saldo op is."
        ),
    )
    agent_api_actief = models.BooleanField(
        default=False,
        help_text="Agent-ingang (MCP) aan voor deze bakkerij; de eigenaar zet dit. ADR-0018.",
    )

    # === Agenda op de website ===
    website_agenda_enabled = models.BooleanField(
        default=False,
        help_text=(
            "Agenda voor een eigen website: de tab Agenda (website) in Instellingen en de "
            "openbare feed /api/website/agenda/. Uit = de tab is weg en de feed bestaat "
            "niet voor deze bakkerij. Zie docs/features/optionele-onderdelen.md."
        ),
    )

    # === Biologische administratie (massabalans, trace, certificaten) ===
    organic_admin_enabled = models.BooleanField(
        default=False,
        help_text=(
            "Administratie voor een biologisch gecertificeerde bakkerij: massabalans, "
            "trace en bio-certificaten. Uit = die pagina's bestaan niet voor deze "
            "bakkerij; inkoop en leveringen blijven werken. "
            "Zie docs/features/optionele-onderdelen.md."
        ),
    )
