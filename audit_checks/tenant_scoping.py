"""Statische tenant-scoping check (AST, test-tijd).

Scant de codebase op ongescoopte queries op tenant-modellen:
``<TenantModel>.objects.{all,filter,get,...}`` zonder een scoping-signaal
(``for_tenant()``, ``tenant=``-kwarg, ``tenant__``-lookup, ``.unscoped``, of
een ``# tenant-unscoped``-marker). Zulke queries kunnen over tenant-grenzen
heen lekken (IDOR).

Bewust statisch i.p.v. runtime: draait voordat code live gaat, dus near-zero
outage-risico. De keerzijde is dat alleen statisch herkenbare patronen worden
gevangen; dynamische paden (``self.model.objects``, aliassen,
``apps.get_model()``, ``Q(tenant=...)``, positionele tenant-args, custom
manager-methodes) vallen buiten bereik. Zie
``docs/features/tenant-scoping-guardrail.md``.

Deze module is GEEN SuperAudit-check: hij heeft bewust geen ``meta``/``run``
paar zodat ``audit_checks`` hem niet auto-registreert. Hij wordt getest via
``tests/test_tenant_scoping.py`` en (vanaf COMMIT_3) bedraad in ``make check``.

Report-modus is default: ``main()`` print violations en faalt niet. De env-var
``TENANT_SCOPING_ENFORCE=1`` is het (in COMMIT_3 te activeren) fail-pad.
"""

from __future__ import annotations

import ast
import os
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Het verwachte aantal modellen met een forward FK/OneToOne naar Tenant.
# Gepind in tests/test_tenant_scoping.py: een nieuw tenant-model laat die test
# bewust falen, zodat iemand de scoping-implicaties bewust afweegt.
# 45 sinds de merge van GoogleBusinessConfig + PeriodCapacityLimit naar feature.
# 46 sinds MolliePayout (fase 5 reconciliatie COMMIT_5; TenantQuerySet + scoping-tests).
# 47 sinds HeartbeatAlarm (observability COMMIT_8): dedup-ledger per tenant/dag,
# tenant-gescoped via TenantQuerySet (operator-cron leest cross-tenant met LIVE_Q).
# 48 sinds RecipeImport (recepten-import COMMIT_3; tenant-scoped op de doel-tenant).
# 49 sinds FailedOutboundEmail (mail-queue COMMIT_1): pre-send dead-letter-store,
# tenant-gescoped via TenantQuerySet, capture scoopt op (tenant_id, idempotency_key).
# Merge feature-mail-queue->feature: beide takken bumpten naar 48 voor een ander model,
# samen dus 49 (47 basis + RecipeImport + FailedOutboundEmail).
# 50 sinds KassaSettings (kassa-pincode COMMIT_1): per-tenant kassa-instellingen, OneToOne->Tenant.
# 51 sinds KassaTrustedDevice (kassa-pincode COMMIT_2): per-tenant vertrouwd apparaat, TenantQuerySet.
# 52 sinds BakerRecipeConvention (recepten-kennisbank COMMIT_6): per-bakker conventie-
# profiel, OneToOne naar Tenant (een profiel per bakkerij), TenantQuerySet-gescoopt.
# (GoldenConventionCase telt NIET mee: platform-breed, geen tenant-FK.)
# 53 sinds ReconciliationAck (drift-verklaren COMMIT_1): generiek "verklaard"-anker voor
# aansluit-afwijkingen, FK naar Tenant, TenantQuerySet-gescoopt.
# 54 sinds AccountingDriftFinding (drift-verklaren COMMIT_2): laatste drift-uitkomst per
# record, FK naar Tenant, TenantQuerySet-gescoopt.
# 55 sinds FreeLinePreset (vrije-verkoop COMMIT_4): per-tenant preset (label + BTW +
# grootboek) voor een los bedrag, FK naar Tenant, FreeLinePresetQuerySet-gescoopt.
# 56 sinds Supplier (SKAL-traceerbaarheid C1): leverancier per tenant (naam + Skal-nr),
# TenantQuerySet-gescoopt; basis voor pakbon-intake en ingredient-match.
# 57 sinds Levering (SKAL-traceerbaarheid C2): binnengekomen pakbon per tenant,
# TenantQuerySet-gescoopt. (Leveringsregel telt NIET mee: scoping via parent Levering,
# zoals RecipeIngredient via Recipe.)
# 58 sinds Voorraadtelling (SKAL-traceerbaarheid C8a): fysieke voorraadtelling per tenant
# (het massabalans-ijkpunt), TenantQuerySet-gescoopt. (SupplierIngredientAlias telt NIET
# mee: scoping via parent Supplier.)
# 59 sinds MollieTerminal (mollie-pinterminal C2): aan een PickupLocation gekoppelde Mollie-
# terminal per tenant, TenantQuerySet-gescoopt; basis voor koppelen en de POS-pin-flow.
# 60 sinds HeldCart (kassa-tafel-opslaan C3): opgeslagen kassa-mandje (los kladje, geen order),
# per tenant, TenantQuerySet-gescoopt; datalaag van de parked-sale-feature.
# 61 sinds MassabalansArchief (massabalans-archiveren C1): bevroren massabalans-momentopname per
# periode (SKAL-bewaarplicht), append-only, per tenant, TenantQuerySet-gescoopt.
# 62 sinds BounceRetry (autoretry-rbl-bounces C2): ledger voor de auto-retry van transiente
# RBL/sender-block-bounces per tenant, TenantQuerySet-gescoopt; durable wachtrij voor de sweep.
# 63 sinds LightspeedConfig (lightspeed-koppeling fase 1 C2): per-tenant kassa-koppeling (eigen,
# los van AccountingConfig), versleutelde OAuth-tokens, TenantQuerySet-gescoopt.
# 64 sinds LightspeedProductLink (lightspeed C2): mapping MadeFlow-product <-> Lightspeed-product
# voor idempotentie/update, per tenant, TenantQuerySet-gescoopt.
# 65 sinds LightspeedSyncLog (lightspeed C2): audit per sync-poging naar Lightspeed, per tenant,
# TenantQuerySet-gescoopt.
# 66 sinds TenantStaffTotpPolicy (rollen-2FA C1): per-(tenant, rol) of 2FA verplicht is,
# TenantQuerySet-gescoopt.
# 67 sinds StockCorrection (voorraad maak-artikel A3): ijkpunt-correctie op de geschatte
# voorraad per maak-artikel (derving/bijgemaakt), TenantQuerySet-gescoopt.
# 68 sinds forecasting.Demand (vraagvoorspeller COMMIT_5): historische vraag per
# (dag, segment, product) uit WooCommerce-seed + MadeFlow-aggregatie, TenantQuerySet-gescoopt.
# 69 sinds forecasting.Event (vraagvoorspeller COMMIT_7): bekende afwijkende dagen
# (marktdag/open dag/actie) als datalaag voor de baseline, TenantQuerySet-gescoopt.
# 70 sinds forecasting.DailyForecast (vraagvoorspeller COMMIT_8): voorspelde vraag per
# (dag, segment) uit de baseline-engine, TenantQuerySet-gescoopt.
# 71 sinds kassa.LostSale (vraagvoorspeller v2 A1): dag-teller nee-verkopen ("uitverkocht"),
# voedt de censored-demand-reconstructie, TenantQuerySet-gescoopt.
# 72 sinds kassa.Leftover (vraagvoorspeller v2 A2): derving per (dag, product) uit de
# dagafsluiting, gedeeld derving-beeld met StockCorrection, TenantQuerySet-gescoopt.
# 73 sinds core.DemoInvite (demo-brug/lead-meter): uitnodiging per tenant met de
# lead-meter-events (DemoInviteEvent hangt via de invite, geen eigen tenant-FK),
# TenantQuerySet-gescoopt.
# 76 sinds de deegpot (deegcap-automatisch): products.DoughPool (het plafond in
# kilo's), products.DoughPoolMember (welk product uit welke pot komt) en
# products.DoughPoolOverride (de kilo's van een losse datum). Alle drie een eigen
# tenant-FK en TenantQuerySet-gescoopt; het lidmaatschap draagt de tenant zelf
# omdat de uniciteit op (tenant, product) ligt.
# 77 sinds het website-thema: pages.PageSection, een blok op een tenant-pagina.
# Eigen tenant-FK en TenantQuerySet-gescoopt, en clean() weigert een blok waarvan
# de pagina bij een andere tenant hoort: zonder die controle zou de tekst van de
# ene bakkerij op de site van de andere kunnen belanden.
# 78 sinds het contactblok: shop.ContactBericht, een bericht van een bezoeker via
# de site. Eigen tenant-FK en TenantManager-gescoopt, net als WorkshopAanvraag.
# 79 sinds website_agenda.AgendaItem (website-agenda, van main): activiteiten die
# de tenant in de backoffice beheert en die de externe site via
# /api/website/agenda/ uitleest, TenantQuerySet-gescoopt.
# 80 sinds de kaarten en uitklapvragen: pages.PageSectionItem, een los item
# onder een blok. Eigen tenant-FK en TenantQuerySet-gescoopt, en clean() weigert
# een item waarvan het blok bij een andere tenant hoort.
# 81 sinds kassa.Table (tafelplan): een tafel op de plattegrond met de lopende
# bestelling erop (current_order), TenantQuerySet-gescoopt.
# 82 sinds kassa.FloorElement (tafelplan-bouwlaag): muren, deuren, ramen en
# inrichting van de zaal, TenantQuerySet-gescoopt.
# 83 sinds payments.DirectDebitMandate (herhaling-incasso COMMIT_1): de machtiging
# van een klant voor automatische incasso op een vaste bestelling. Eigen tenant-FK
# en TenantQuerySet-gescoopt; Payment draagt zelf geen tenant (die resolvet via
# order of factuur), dus het mandaat draagt hem wel.
# 84 sinds production.OvenScreenDevice (ovenwekker COMMIT_6): een zelfstandig,
# intrekbaar devicecredential waarvan alleen de SHA-256-hash wordt opgeslagen.
# Eigen tenant-FK en TenantQuerySet-gescoopt; geen medewerker- of kassaprincipal.
# 85 sinds recurring_orders.RecurringCheckoutIntent (security-response COMMIT_08):
# duurzame keuze bij een bronorder, expliciet tenant-gescoopt via TenantQuerySet.
# 86 sinds recurring_orders.ScheduleExtraLine (eenmalig toevoegen COMMIT_1): een
# eenmalige extra regel op een vaste bestelling, open tot de generator hem verbruikt.
# Eigen tenant-FK en TenantQuerySet-gescoopt.
# 87 sinds sourcing.Inkoopfactuur (levering met de hand + factuur COMMIT_7): de
# inkoopfactuur die weken na de levering binnenkomt en de prijzen erbij brengt.
# Eigen tenant-FK en TenantQuerySet-gescoopt; InkoopfactuurRegel draagt zelf geen
# tenant (die resolvet via de factuur), zoals Leveringsregel dat via de levering doet.
# 88 sinds kassa.Kastelling (kassatelling COMMIT_1): een telling van de
# kassalade met de bevroren vergelijking tegen het systeem-kasgeld. Eigen
# tenant-FK en TenantQuerySet-gescoopt.
# 89 sinds orders.PakbonPrintAgent (pakbon autoprint COMMIT_1a): een intrekbaar
# machinecredential voor de print-agent in de bakkerij, alleen de SHA-256-hash
# opgeslagen. Eigen tenant-FK en TenantQuerySet-gescoopt.
# 90 sinds orders.PakbonPrintRun (pakbon autoprint COMMIT_3b): een ophaalronde van
# de print-agent (dag, aantal, tijdstip). Eigen tenant-FK en TenantQuerySet-gescoopt.
# 91 sinds orders.PakbonPrintAlarm (pakbon autoprint COMMIT_4): dedupe-marker voor de
# gemist-mail per (tenant, datum). Eigen tenant-FK en TenantQuerySet-gescoopt.
# 92 sinds gifts.GiftCampaign (cadeautje COMMIT_02): vast cadeauproduct per
# campagne, eigen tenant-FK en TenantQuerySet-gescoopt.
# 93 sinds gifts.GiftGrant (cadeautje COMMIT_03): uitgegeven recht met eigen
# tenant-FK, vaste product/termijn en TenantQuerySet-scoping.
# 95 sinds customers.NewsletterConsent en NewsletterConsentEvent (COMMIT_04):
# actuele status en historie hebben elk een eigen tenant-FK en gescoopte manager.
# 97 sinds notifications.BroadcastDelivery: tenantgebonden providerberichtbewijs.
# 98 sinds recurring_orders.ScheduleRunException (herhaalbestelling COMMIT_09): uitzondering
# per leverdatum met eigen tenant-FK en TenantQuerySet-scoping.
# 100 sinds integrations.VervoerderKoppeling + Zending (verzenden per post COMMIT_16b): elk
# een eigen tenant-FK en TenantQuerySet-scoping.
# 102 sinds orders.Retour + RetourCode (verzenden per post COMMIT_24): elk een eigen
# tenant-FK en TenantQuerySet-scoping; RetourRegel volgt de tenant via de retour.
# 103 sinds notifications.Verzendmails (verzendflow COMMIT_05): OneToOne op tenant met
# TenantQuerySet-scoping.
# 104 sinds orders.Herroeping (herroepingsknop COMMIT_01): tenant-FK en TenantQuerySet-
# scoping; HerroepingRegel volgt de tenant via de herroeping.
# 106 sinds promotions.PromoCode + PromoRedemption (actiecodes COMMIT_1): elk een eigen
# tenant-FK en TenantQuerySet-scoping.
# 107 sinds orders.ReceptMail (digitale downloads COMMIT_01): tenant-FK en TenantQuerySet-
# scoping.
# 108 sinds sourcing.BioCertificaat (vindbaarheid COMMIT_02): tenant-FK en
# TenantQuerySet-scoping.
# 109 sinds sourcing.Analyse (vindbaarheid COMMIT_07): tenant-FK en TenantQuerySet-
# scoping; AnalyseWaarde volgt de tenant via de analyse.
# 110 sinds shop.IndexNowMelding (vindbaarheid COMMIT_13): tenant-FK en
# TenantQuerySet-scoping.
# 111 sinds customers.Verkooppunt (vindbaarheid, verkooppunten): tenant-FK en
# TenantQuerySet-scoping; klant van een andere bakkerij geweigerd in clean().
# 112 sinds products.ProductTranslation (meertaligheid COMMIT_31): tenant-FK en TenantQuerySet-
# scoping; save() weigert een tenant die niet die van het product is.
# 114 sinds products.ProductCategoryTranslation + ProductOptionTranslation (meertaligheid
# COMMIT_32): elk tenant-FK en TenantQuerySet-scoping; save() weigert een andere brontenant.
# 117 sinds pages.PageTranslation, PageSectionTranslation en PageSectionItemTranslation
# (meertaligheid COMMIT_33): elk tenant-FK en TenantQuerySet-scoping; save() weigert een andere
# brontenant.
# 119 sinds shop.FaqItemTranslation + TenantTextTranslation (meertaligheid COMMIT_34): elk
# tenant-FK en TenantQuerySet-scoping; save() weigert een andere brontenant.
# 121 sinds branding.BrandKitTranslation + notifications.VerzendmailsTranslation (meertaligheid
# COMMIT_35): elk tenant-FK en TenantQuerySet-scoping; save() weigert een andere brontenant.
# 122 sinds orders.PickupLocationTranslation (meertaligheid COMMIT_38): tenant-FK en
# TenantQuerySet-scoping; save() weigert een andere brontenant.
# 125 met shop.KennisVraag (vraagpagina's in de winkel, f800bef51, via feature): tenant-FK en
# TenantQuerySet-scoping.
# 128 sinds production.BereidingsGroep, BereidingsVerkoopdag en WinkelBodem (winkelpot COMMIT_01):
# elk tenant-FK en TenantQuerySet-scoping; clean() en de opslagservice weigeren een andere tenant.
# 130 sinds production.BereidingVastlegging en BereidStand (winkelpot COMMIT_03): tenant-FK en
# TenantQuerySet-scoping; alleen de vastlegservice schrijft ze.
# 131 sinds production.GemeldeBak (winkelpot COMMIT_13, ADR-0017): tenant-FK en
# TenantQuerySet-scoping; alleen meld_bak schrijft en weigert een product van een andere tenant.
# 132 sinds production.OnlineReservering (reserveer direct): tenant-FK en TenantQuerySet-scoping;
# clean() weigert een order van een andere tenant, alleen de reserveer-services schrijven.
# 133 sinds shop.KennisArtikel (artikelen in de kennisrubriek): tenant-FK en TenantQuerySet-
# scoping; alleen zet_kennisartikel (vulcommando) schrijft, lezen via for_tenant.
# 134 sinds api.AgentToken (agent-ingang, ADR-0018): tenant-FK en TenantQuerySet-scoping; de
# authenticator zoekt alleen binnen de host-tenant.
# 135 sinds api.AgentCallLog (agent-oproeplog): tenant-FK en TenantQuerySet-scoping; alleen
# AgentAPIView schrijft, de opruimcron is bewust platform-breed (gemarkeerd).
# 136 sinds api.AgentVoorstel (agent-wijziging in twee stappen): tenant-FK en TenantQuerySet-
# scoping; alleen orders/services/agent_wijziging.py schrijft.
# 137 sinds orders.ManualDiscount (handmatige korting aan de kassa): tenant-FK, alleen
# apply_handmatige_korting schrijft (tenant van de order); lezen met tenant_id=order.tenant_id.
# 138 sinds notifications.NewsletterSend (afmelden met één klik): verzendlog per tenant, tag en
# adres; eigen tenant-FK en TenantQuerySet-scoping, alleen newsletter_send schrijft.
# 139 sinds payments.PinAttemptEvent (logboek van de pinpoging, ADR-0020): tenant-FK en
# TenantQuerySet-scoping; alleen record_pin_event schrijft, met de tenant van de betaling zelf.
# 141 sinds orders.NoRevenueReason en orders.OrderNoRevenue (afrekenkeuze bij afronden): beide
# met tenant-FK en TenantQuerySet-scoping; alleen orders/services/order_settlement.py schrijft
# (tenant van de order) en weigert een reden van een andere bakkerij.
# 142-147 sinds de brede agent-sleutel (ADR-0019): api.AgentLogboek, AgentLogboekAnker,
# AgentLogboekIP, AgentOntgrendeling, AgentBeheerVoorstel en AgentInstelling; elk een tenant-FK,
# schrijven alleen via api/services (logboek alleen-toevoegen); de nachtcron is bewust
# platform-breed (gemarkeerd).
# 148 sinds payments.PinReceipt (bewaarde pinbonnen, CCV_8): tenant-FK en TenantQuerySet-scoping;
# alleen store_pin_receipt schrijft, met de tenant die de stekker bij het lezen meekrijgt.
# 149 sinds integrations.LabelHuisstijl (huisstijllabel bij verzenden): één per tenant, tenant-FK
# en TenantQuerySet-scoping.
# 151 sinds orders.AccountingEntry en orders.AccountingDelivery (boekingenlijst, ADR-0021): beide
# met tenant-FK en een TenantQuerySet die wijzigen en verwijderen weigert; schrijven gaat alleen
# via orders/services/accounting_entries.py, verwijderen alleen via accounting_entry_purge.py.
# 153 sinds orders.AccountingReadback en orders.AccountingReadCursor (teruglezen uit Exact, ADR-0021
# aanvulling 26 nov 2026): tenant-FK en TenantQuerySet; de terugleesrij weigert wijzigen en
# verwijderen zoals de lijst; schrijven alleen via orders/services/providers/exact_readback.py.
# +1 RecipeVersion (ADR-0023, receptversies).
# +5 kassa.ProductieSoort, BonPrinter, PrintRoute, PrintJob en PrintBrug (ADR-0024): tenant-FK en
# TenantQuerySet-scoping.
# +2 products.Keuzelijst en ProductKeuzelijst (ADR-0025): tenant-FK en TenantQuerySet-scoping;
# clean() weigert een lijst of product van een andere bakkerij.
# +1 orders.InvoiceReceipt (Exact COMMIT_12a, ontvangsten op facturen): tenant-FK en
# TenantQuerySet; de bakkerij volgt altijd uit de factuur (orders/services/invoice_receipts.py).
# +3 kassa.Kaslade, KasladeLocatie en BetalingKaslade (PLAN_KASLADES): tenant-FK; de koppelingen
# volgen de bakkerij van hun locatie en betaling (kassa/services/kaslade_betaling.py).
# +1 orders.AccountingSetupDraft (boekhoudwizard W6): concept van de wizard, één per tenant,
# tenant-FK en TenantQuerySet; alleen orders/services/setup_wizard/draft.py schrijft.
# +1 orders.AccountantInvite (boekhoudwizard W9): link voor de boekhouder, alleen de hash, tenant-FK
# en TenantQuerySet; alleen orders/services/setup_wizard/invite.py schrijft.
# +2 vouchers.GiftVoucher en GiftVoucherMutation (PLAN_KASSA_CADEAUBON): tenant-FK en
# TenantQuerySet; alleen vouchers/services schrijft, de mutatie volgt de bakkerij van de bon.
# +1 orders.InterneRetour (eigen verkooppunten VP-6a): over na de markt, tenant-FK en
# TenantQuerySet; alleen orders/services/interne_voorstel.py schrijft, met de tenant van de order.
# +1 notifications.LatestNewsletter (welkomstnieuwsbrief): OneToOne naar Tenant, één rij per
# bakkerij; alleen de beheeropdracht bewaar_laatste_nieuwsbrief schrijft.
EXPECTED_TENANT_MODEL_COUNT = 171

# Marker waarmee een bewust ongescoopte query wordt vrijgesteld.
UNSCOPED_MARKER = "# tenant-unscoped"

# Standaard ORM-methodes die een tenant-model over alle tenants heen kunnen
# raken als ze ongescoopt op ``.objects`` worden aangeroepen. Custom
# manager-methodes staan hier bewust NIET in (gedocumenteerde grens): die
# scopen vaak intern en zouden anders false positives geven.
QUERY_METHODS: frozenset[str] = frozenset(
    {
        "all",
        "filter",
        "exclude",
        "get",
        "first",
        "last",
        "latest",
        "earliest",
        "count",
        "exists",
        "aggregate",
        "annotate",
        "values",
        "values_list",
        "in_bulk",
        "iterator",
        "get_or_create",
        "update_or_create",
        "update",
        "delete",
        "dates",
        "datetimes",
        "order_by",
        "only",
        "defer",
        "distinct",
        "reverse",
        "using",
        "alias",
        "select_related",
        "prefetch_related",
        "select_for_update",
    }
)

# De methode die scoping levert (core.managers.TenantScopedQuerySetMixin).
SCOPING_METHOD = "for_tenant"

# Keyword-namen die als tenant-scoping tellen.
_TENANT_KWARGS = frozenset({"tenant", "tenant_id"})

# Directories die nooit gescand worden. Naast caches/vendored ook ``migrations``
# (auto-generated) en alle ``tests``-dirs (test-code mag bewust ongescoopt zijn).
_EXCLUDED_PARTS: frozenset[str] = frozenset(
    {
        ".venv",
        "venv",
        ".git",
        ".claude",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "migrations",
        "staticfiles",
        "docs",
        "tests",
        "tests-browser",
        "goldens",
        "audit_results",
    }
)

# Tooling die per definitie cross-tenant is en geen klant-input verwerkt en dus
# bewust niet bewaakt wordt: management commands (operator/cron), losse
# dev-scripts, en platform_admin (de SaaS-beheerdersview die juist over alle
# tenants telt). Plus ``admin.py`` (Django-admin, alleen operator). Een klant
# kan deze paden nooit aanroepen, dus een gemiste scoping hier is geen IDOR.
# Zie docs/features/tenant-scoping-guardrail.md.
_TOOLING_PARTS: frozenset[str] = frozenset({"management", "commands", "scripts", "platform_admin"})


@dataclass(frozen=True)
class Violation:
    """Een ongescoopte query op een tenant-model."""

    filename: str
    line: int
    model: str
    method: str

    def __str__(self) -> str:
        return (
            f"{self.filename}:{self.line} {self.model}.objects.{self.method}(...) "
            "zonder tenant-scoping (for_tenant/tenant=/.unscoped/# tenant-unscoped)"
        )


def tenant_model_names() -> set[str]:
    """Namen van modellen met een forward FK/OneToOne naar Tenant.

    Detectie op het relatie-doel (``related_model is Tenant``), niet op de
    veldnaam, zodat reverse-relaties en niet-Tenant ``tenant``-velden buiten
    beschouwing blijven. Tenant zelf valt vanzelf af (heeft geen FK naar
    zichzelf). Vereist een opgezette Django-omgeving.
    """
    from django.apps import apps
    from django.db.models import ForeignKey, OneToOneField

    from core.models import Tenant

    names: set[str] = set()
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if isinstance(field, ForeignKey | OneToOneField) and field.related_model is Tenant:
                names.add(model.__name__)
                break
    return names


def _is_objects_on_tenant_model(node: ast.AST, tenant_models: set[str]) -> str | None:
    """Return de model-naam als ``node`` ``<TenantModel>.objects`` is, anders None."""
    if (
        isinstance(node, ast.Attribute)
        and node.attr == "objects"
        and isinstance(node.value, ast.Name)
        and node.value.id in tenant_models
    ):
        return node.value.id
    return None


def _build_parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    """Map elke node naar zijn directe parent (ast heeft geen parent-pointers)."""
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _walk_chain(
    objects_node: ast.AST, parents: dict[ast.AST, ast.AST]
) -> tuple[list[str], set[str], ast.AST]:
    """Klim de method-chain op vanaf een ``.objects``-node.

    Retourneert (methode-namen in volgorde, directe keyword-namen over de hele
    keten, de buitenste node van de keten). Een keten is een aaneenschakeling
    van attribute-accesses (``.filter``) en calls (``(...)``) die op
    ``.objects`` voortbouwt, bv. ``Model.objects.filter(...).update(...)``.
    """
    attrs: list[str] = []
    kwargs: set[str] = set()
    current: ast.AST = objects_node
    while True:
        parent = parents.get(current)
        if isinstance(parent, ast.Attribute) and parent.value is current:
            attrs.append(parent.attr)
            current = parent
        elif isinstance(parent, ast.Call) and parent.func is current:
            for keyword in parent.keywords:
                if keyword.arg is not None:
                    kwargs.add(keyword.arg)
            current = parent
        else:
            break
    return attrs, kwargs, current


def _is_scoped(attrs: list[str], kwargs: set[str]) -> bool:
    """True als de keten een tenant-scoping-signaal bevat."""
    if SCOPING_METHOD in attrs:
        return True
    return any(kw in _TENANT_KWARGS or kw.startswith("tenant__") for kw in kwargs)


_LAZY_METHODS = frozenset(
    {
        "all",
        "filter",
        "exclude",
        "order_by",
        "only",
        "defer",
        "distinct",
        "reverse",
        "using",
        "alias",
        "select_related",
        "prefetch_related",
        "select_for_update",
        "annotate",
    }
)
_SHORTCUTS = frozenset({"get_object_or_404", "get_list_or_404"})


def _shortcut_names(tree: ast.Module) -> set[str]:
    """Vertrouw alleen module-imports zonder zichtbare naamoverschrijving."""
    names = {
        alias.asname or alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        and node.level == 0
        and node.module == "django.shortcuts"
        for alias in node.names
        if alias.name in _SHORTCUTS
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            names.discard(node.id)
        elif isinstance(node, ast.arg):
            names.discard(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.discard(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                if not (
                    isinstance(node, ast.ImportFrom)
                    and node.level == 0
                    and node.module == "django.shortcuts"
                    and alias.name in _SHORTCUTS
                ):
                    names.discard(alias.asname or alias.name.split(".")[0])
    return names


def _shortcut_scope(
    outermost: ast.AST, attrs: list[str], parents: dict[ast.AST, ast.AST], names: set[str]
) -> set[str]:
    """Django past shortcutfilters toe op een nog niet geëvalueerde queryset."""
    parent = parents.get(outermost)
    if not (
        isinstance(parent, ast.Call)
        and parent.args
        and parent.args[0] is outermost
        and isinstance(parent.func, ast.Name)
        and parent.func.id in names
        and all(attr in _LAZY_METHODS for attr in attrs)
    ):
        return set()
    return {kw.arg for kw in parent.keywords if kw.arg is not None}


def _has_marker(source_lines: list[str], start: int, end: int) -> bool:
    """True als een ``# tenant-unscoped``-marker bij de query staat.

    Gescand wordt de regel direct boven de query (``start - 1``) t/m de laatste
    chain-regel (``end``). De regel-erboven is nodig omdat veel queries al tegen
    de 100-tekens regellengte aanzitten en een trailing comment er niet bij past.
    """
    for lineno in range(start - 1, end + 1):
        if not 1 <= lineno <= len(source_lines):
            continue
        line = source_lines[lineno - 1]
        if lineno == start - 1 and not line.lstrip().startswith("#"):
            continue
        if UNSCOPED_MARKER in line:
            return True
    return False


def scan_source(
    source: str, tenant_models: set[str], filename: str = "<snippet>"
) -> list[Violation]:
    """Scan een stuk broncode op ongescoopte tenant-queries.

    Pure functie (alleen ``ast``): geschikt voor test-of-test met inline
    snippets. Files met een syntax-error leveren een lege lijst (overslaan,
    niet crashen).
    """
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError:
        return []

    source_lines = source.splitlines()
    parents = _build_parent_map(tree)
    shortcuts = _shortcut_names(tree)
    violations: list[Violation] = []

    for node in ast.walk(tree):
        model = _is_objects_on_tenant_model(node, tenant_models)
        if model is None:
            continue
        attrs, kwargs, outermost = _walk_chain(node, parents)
        if not attrs or attrs[0] not in QUERY_METHODS:
            continue
        if _is_scoped(attrs, kwargs | _shortcut_scope(outermost, attrs, parents, shortcuts)):
            continue
        start: int = getattr(node, "lineno", 1)
        end: int = (
            getattr(outermost, "end_lineno", None) or getattr(outermost, "lineno", None) or start
        )
        statement = parents.get(outermost)
        marker_start = start
        if isinstance(statement, ast.Assign | ast.AnnAssign) and statement.value is outermost:
            marker_start = statement.lineno
        if _has_marker(source_lines, marker_start, end):
            continue
        violations.append(Violation(filename=filename, line=start, model=model, method=attrs[0]))

    return violations


def _is_excluded(path: Path, root: Path) -> bool:
    """True als ``path`` niet bewaakt wordt.

    Overgeslagen: caches/vendored/migrations/tests (``_EXCLUDED_PARTS``),
    tooling die per definitie cross-tenant is (``_TOOLING_PARTS``),
    ``admin.py`` (Django-admin), en test-bestanden (``test*``).
    """
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    if any(part in _EXCLUDED_PARTS or part in _TOOLING_PARTS for part in parts):
        return True
    if path.name == "admin.py":
        return True
    return path.name.startswith("test")


def scan_tree(root: Path, tenant_models: set[str]) -> list[Violation]:
    """Scan alle ``.py`` files onder ``root`` (skip migrations + test-bestanden)."""
    violations: list[Violation] = []
    for py_file in root.rglob("*.py"):
        if _is_excluded(py_file, root):
            continue
        try:
            source = py_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = py_file.relative_to(root).as_posix()
        violations.extend(scan_source(source, tenant_models, filename=rel))
    return violations


def enforcement_enabled() -> bool:
    """True tenzij de escape ``TENANT_SCOPING_ENFORCE=0`` gezet is.

    De check is een harde gate by default (zowel in ``main()`` als in de
    test-suite-gate ``tests/test_tenant_scoping.py``). ``TENANT_SCOPING_ENFORCE=0``
    degradeert hem naar rapporteren - bewuste escape voor een noodgeval of
    hotfix waar een onverwachte false-positive anders een deploy zou blokkeren.
    """
    return os.environ.get("TENANT_SCOPING_ENFORCE", "1") != "0"


def main() -> int:
    """Scan de codebase en print violations.

    Enforce by default (exit 1 bij violations); ``TENANT_SCOPING_ENFORCE=0``
    degradeert naar rapporteren (exit 0). Zie ``enforcement_enabled``.
    """
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bakery_backoffice.settings.test")
    django.setup()

    tenant_models = tenant_model_names()
    violations = scan_tree(PROJECT_ROOT, tenant_models)

    if violations:
        print(f"Tenant-scoping: {len(violations)} ongescoopte quer(y/ies) gevonden:")
        for violation in violations:
            print(f"  {violation}")
    else:
        print("Tenant-scoping: geen ongescoopte queries gevonden.")

    if violations and enforcement_enabled():
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
