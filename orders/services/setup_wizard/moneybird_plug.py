"""Inrichtingsstekker voor Moneybird (PLAN_BOEKHOUDWIZARD, W4; ADR-0022 regel 5).

Moneybird staat niet op de boekafspraak (``providers/registry.py``) en dat blijft zo: deze
stekker raakt alleen de inrichting, niet het boekpad. Hij schrijft dezelfde sleutels als de
bestaande schermen (keuze eigenaar 30 nov, 1a), alleen aanvullend:

- omzet per tarief in ``ledger_accounts_mapping`` (``omzet_9``/``omzet_21``/``omzet_0``).
  Optioneel: ingevuld zet Moneybird om naar boeken per tarief (ADR-0014), leeg = per
  productcategorie. Leeg blijft dus leeg;
- per productcategorie: een rekening per rubriek en ``0000`` (Overig) in dezelfde mapping. Alleen
  verplicht als omzet niet per tarief gaat, want dan zoekt de nachtelijke boeking elke regel zo op
  (keuze eigenaar 2 dec, 1a; voorheen alleen op de oude kaart);
- online betalingen op ``ledger_accounts_mapping["1300"]``;
- kasboek (contant en pin) en bitcoin als ``cash_financial_account_id`` en
  ``bitcoin_financial_account_id``;
- kasboek per kassalade naast de standaard (``KASLA_ACCOUNTS_KEY``, PLAN_KASLADES), optioneel;
  leeg = het kasboek hierboven. Zelfde vorm als de oude kasboekkaart (10c1, 2 dec 2026);
- ``auto_book_invoices`` op de koppeling;
- voor de kastellingen (PLAN_MONEYBIRD_KASTELLINGEN) de grootboeken voor de afdracht en het
  kasverschil (``moneybird_kastelling.KRUISPOSTEN_KEY``/``KASVERSCHIL_KEY``), optioneel en zonder
  voorstel zoals bij Exact en SnelStart; leeg = geen tellingen boeken.

Andere sleutels (rubrieken, 1600, kas, 0000) blijven staan. Geen administratiekeuze en geen
dagboeken; de startdatum staat op de koppeling en blijft leeg als hij leeg was.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.services.accounting_ledger_options import ledger_mapping_rows, ledger_options
from orders.services.accounting_lines import (
    DEFAULT_LEDGER_CATEGORY,
    REVENUE_RATE_KEYS,
    uses_revenue_per_rate,
)
from orders.services.accounting_setup_card import books_from_options
from orders.services.daily_revenue_payment_sync import (
    BITCOIN_ACCOUNT_KEY,
    CASH_ACCOUNT_KEY,
    KASLA_ACCOUNTS_KEY,
)
from orders.services.providers import moneybird_kastelling as tellingen
from orders.services.setup_wizard.contract import (
    STEP_CONNECT,
    STEP_INVOICES,
    STEP_MONEY,
    STEP_REVENUE_VAT,
    STEP_START_DATE,
    Field,
    LoginHelp,
    LoginLink,
    Option,
    PlugFacts,
    Step,
    Suggestion,
)
from orders.services.setup_wizard.suggest import Rule, suggest

MAPPING_KEY = "ledger_accounts_mapping"
ONLINE_KEY = "1300"
AUTO_BOOK = "auto_book_invoices"
YES, NO = "1", "0"
_LABELS = {"omzet_9": "Omzet 9%", "omzet_21": "Omzet 21%", "omzet_0": "Omzet 0%"}
_FINANCIAL_KEYS = (CASH_ACCOUNT_KEY, BITCOIN_ACCOUNT_KEY)
_COUNT_KEYS = (tellingen.KRUISPOSTEN_KEY, tellingen.KASVERSCHIL_KEY)
_RULES: dict[str, Rule] = {
    "omzet_9": Rule(words=("laag",)),
    "omzet_21": Rule(words=("hoog",)),
    "omzet_0": Rule(words=("0%", "geen btw")),
    ONLINE_KEY: Rule(codes=("1300",)),
    CASH_ACCOUNT_KEY: Rule(words=("kas",)),
    BITCOIN_ACCOUNT_KEY: Rule(words=("bitcoin",)),
}


def _creds(config: Any) -> dict[str, Any]:
    return dict(config.credentials or {})


def _mapping(config: Any) -> dict[str, Any]:
    return dict(_creds(config).get(MAPPING_KEY) or {})


def _rubrieken(config: Any) -> list[tuple[str, str]]:
    """``(code, categorieën)`` per rubriek van deze bakkerij, plus Overig als er regels zonder
    rubriek kunnen zijn. Zelfde bron als de oude kaart (``ledger_mapping_rows``)."""
    from products.models import ProductCategory

    tenant = config.tenant
    rows = [(r["code"], ", ".join(r["names"])) for r in ledger_mapping_rows(config, tenant)]
    if ProductCategory.objects.for_tenant(tenant).filter(ledger_category="").exists():
        rows.append((DEFAULT_LEDGER_CATEGORY, ""))
    return rows


def _rubriek_label(code: str) -> str:
    return "Overig" if code == DEFAULT_LEDGER_CATEGORY else f"Rubriek {code}"


def _ledger_ids(config: Any) -> set[str]:
    return {o["id"] for o in ledger_options(config)}


def _financial_ids(config: Any) -> set[str]:
    return {str(a.get("id") or "") for a in _creds(config).get("financial_accounts") or []}


class MoneybirdPlug:
    """Wat Moneybird de wizard levert."""

    def login_help(self) -> LoginHelp:
        return LoginHelp(
            links=(
                LoginLink(
                    "Open Moneybird",
                    "https://moneybird.com/",
                    "Heb je al een account? Log daar in.",
                ),
                LoginLink(
                    "Bekijk Moneybird",
                    "https://www.moneybird.nl/",
                    "Nog geen Moneybird? Overleg met je boekhouder.",
                ),
            )
        )

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]:
        revenue = tuple(
            Field(
                key,
                _LABELS[key],
                help="Leeg: boeken per productcategorie",
                kind="ledger",
                required=False,
            )
            for key in ("omzet_9", "omzet_21", "omzet_0")
        ) + tuple(
            Field(
                code,
                _rubriek_label(code),
                help=f"{names or 'producten zonder rubriek'}; alleen nodig zonder omzet per tarief",
                kind="ledger",
                required=False,
            )
            for code, names in _rubrieken(config)
        )
        money = [
            Field(CASH_ACCOUNT_KEY, "Kasboek", help="contant en pin", kind="financial"),
            Field(ONLINE_KEY, "Online en betaallink", help="tussenrekening", kind="ledger"),
        ]
        if facts.bitcoin:
            money.append(Field(BITCOIN_ACCOUNT_KEY, "Bitcoin", kind="financial"))
        money += [
            Field(
                f"kasla_{la}",
                f"Kassalade {naam}",
                help="Leeg: hetzelfde kasboek als hierboven",
                kind="financial",
                required=False,
            )
            for la, naam in facts.setup.lades
        ]
        money += _count_fields()
        return [
            Step(STEP_CONNECT),
            Step(
                STEP_START_DATE,
                (
                    Field(
                        "books_from",
                        "Startdatum",
                        help="Leeg: MadeFlow boekt alles wat nog niet geboekt is",
                        kind="months",
                        required=False,
                    ),
                ),
            ),
            Step(STEP_REVENUE_VAT, revenue),
            Step(STEP_MONEY, tuple(money)),
            Step(STEP_INVOICES, (Field(AUTO_BOOK, "Facturen automatisch boeken", kind="yesno"),)),
        ]

    def options(self, config: Any, field: Field) -> list[Option]:
        if field.key in _COUNT_KEYS:
            # Niet het grootboek van een kasboek of bank: daar staat de kas zelf.
            return [o for o in _ledgers(config) if tellingen.usable_ledger(config, o.id)]
        if field.kind == "ledger":
            return _ledgers(config)
        if field.kind == "financial":
            rows = _creds(config).get("financial_accounts") or []
            return [
                Option(id=str(a.get("id") or ""), code="", name=str(a.get("name") or ""))
                for a in rows
            ]
        if field.kind == "yesno":
            return [Option(id=YES, code=YES, name="Ja"), Option(id=NO, code=NO, name="Nee")]
        if field.kind == "months":
            return [
                Option(id=d.isoformat(), code=d.isoformat(), name=d.strftime("%m-%Y"))
                for d in books_from_options(timezone.localdate())
            ]
        return []

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        """Omzet per tarief alleen als de bakker al per tarief boekt: anders boekt hij stil anders."""
        rule = _RULES.get(field.key)
        if rule is None or (
            field.key in REVENUE_RATE_KEYS and not uses_revenue_per_rate(_mapping(config))
        ):
            return None
        return suggest(self.options(config, field), rule)

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        return option.id in {o.id for o in self.options(config, field)}

    def current(self, config: Any) -> dict[str, Any]:
        """De huidige inrichting; een sleutel die er niet is, staat er ook hier niet."""
        mapping, creds = _mapping(config), _creds(config)
        keys = (*REVENUE_RATE_KEYS, ONLINE_KEY, *(code for code, _ in _rubrieken(config)))
        answers: dict[str, Any] = {k: str(mapping[k]) for k in keys if mapping.get(k)}
        answers |= {k: str(creds[k]) for k in (*_FINANCIAL_KEYS, *_COUNT_KEYS) if creds.get(k)}
        answers |= {
            f"kasla_{la}": str(v) for la, v in (creds.get(KASLA_ACCOUNTS_KEY) or {}).items()
        }
        answers[AUTO_BOOK] = YES if config.auto_book_invoices else NO
        return answers

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]:
        def get(key: str) -> str:
            return str(answers.get(key) or "")

        ledgers, financial = _ledger_ids(config), _financial_ids(config)
        errors = [
            f"Kies voor {_LABELS[k].lower()} een rekening uit je administratie."
            for k in REVENUE_RATE_KEYS
            if get(k) and get(k) not in ledgers
        ]
        per_rate = any(get(k) for k in REVENUE_RATE_KEYS)
        for code, _names in _rubrieken(config):
            if get(code) and get(code) not in ledgers:
                errors.append(
                    f"Kies voor {_rubriek_label(code)} een rekening uit je administratie."
                )
            elif not per_rate and not get(code):
                errors.append(
                    f"Kies een rekening voor {_rubriek_label(code)}, of boek de omzet per tarief."
                )
        if get(ONLINE_KEY) not in ledgers:
            errors.append("Kies de tussenrekening voor online betalingen.")
        if get(CASH_ACCOUNT_KEY) not in financial:
            errors.append("Kies het kasboek voor contant en pin.")
        if (facts.bitcoin or get(BITCOIN_ACCOUNT_KEY)) and get(
            BITCOIN_ACCOUNT_KEY
        ) not in financial:
            errors.append("Kies de rekening voor bitcoin.")
        errors += [
            f"Kies voor kassalade {naam} een kasboek uit je administratie."
            for la, naam in facts.setup.lades
            if get(f"kasla_{la}") and get(f"kasla_{la}") not in financial
        ]
        errors += _count_errors(config, get)
        if get(AUTO_BOOK) not in (YES, NO):
            errors.append("Kies of facturen automatisch geboekt worden.")
        return errors

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None:
        """Alles of niets, alleen aanvullend; zonder wijziging wordt er niets opgeslagen."""
        # audit: geen gebruikersactie - confirm_draft logt het bevestigen van de wizard
        errors = self.validate(config, answers, facts)
        if errors:
            raise AccountingSyncError(" ".join(errors))
        creds = _creds(config)
        mapping = _merged_mapping(_mapping(config), answers, [c for c, _ in _rubrieken(config)])
        new_creds = {**creds, MAPPING_KEY: mapping}
        for key in _FINANCIAL_KEYS:
            _keep_or_set(new_creds, key, answers.get(key))
        kasla = {
            la: str(answers[f"kasla_{la}"])
            for la, _naam in facts.setup.lades
            if answers.get(f"kasla_{la}")
        }
        if kasla or creds.get(KASLA_ACCOUNTS_KEY) is not None:
            # Zoals de oude kaart: de hele keuze per kassalade, leeg maakt leeg.
            new_creds[KASLA_ACCOUNTS_KEY] = kasla
        for key in _COUNT_KEYS:
            # Optioneel: leeg maakt leeg (geen tellingen), maar alleen als de vraag er was.
            if answers.get(key):
                _keep_or_set(new_creds, key, answers[key])
            elif key in answers:
                new_creds.pop(key, None)
        auto_book = str(answers[AUTO_BOOK]) == YES
        fields = []
        if new_creds != creds:
            config.credentials = new_creds
            fields.append("credentials")
        if auto_book != config.auto_book_invoices:
            config.auto_book_invoices = auto_book
            fields.append(AUTO_BOOK)
        if fields:
            config.save(update_fields=[*fields, "updated_at"])


def _count_fields() -> list[Field]:
    """Kastelling: optioneel en zonder voorstel, zelfde woorden als Exact en SnelStart."""
    return [
        Field(
            tellingen.KRUISPOSTEN_KEY,
            "Afdracht naar de bank",
            help="Na elke kastelling; meestal kruisposten. Leeg: MadeFlow boekt geen tellingen",
            kind="ledger",
            required=False,
        ),
        Field(
            tellingen.KASVERSCHIL_KEY,
            "Kasverschillen",
            help="Verschil tussen geteld en verwacht",
            kind="ledger",
            required=False,
        ),
    ]


def _count_errors(config: Any, get: Any) -> list[str]:
    kruis, verschil = get(tellingen.KRUISPOSTEN_KEY), get(tellingen.KASVERSCHIL_KEY)
    errors = [
        f"Kies voor {label} een grootboek uit je administratie, niet dat van een kasboek of bank."
        for value, label in ((kruis, "de afdracht naar de bank"), (verschil, "kasverschillen"))
        if value and not tellingen.usable_ledger(config, value)
    ]
    if kruis and kruis == verschil:
        errors.append("Kies voor de afdracht en de kasverschillen twee verschillende grootboeken.")
    return errors


def _ledgers(config: Any) -> list[Option]:
    """De grootboeken van de koppeling, met het rekeningnummer voor het voorstel."""
    numbers = {
        str(a.get("id") or ""): str(a.get("account_id") or "")
        for a in _creds(config).get("ledger_accounts") or []
        if isinstance(a, dict)
    }
    options = []
    for o in ledger_options(config):
        number = numbers.get(o["id"], "")
        # Het label is al "<nummer> - <naam>"; het nummer staat apart, anders staat het dubbel.
        name = o["label"].removeprefix(f"{number} - ") if number else o["label"]
        options.append(Option(id=o["id"], code=number, name=name))
    return options


def _keep_or_set(target: dict[str, Any], key: str, value: Any) -> None:
    """Zet een gekozen waarde; een gelijke waarde blijft byte-gelijk staan, leeg wist niets."""
    if value and str(target.get(key) or "") != str(value):
        target[key] = str(value)


def _merged_mapping(
    mapping: dict[str, Any], answers: dict[str, Any], rubrieken: list[str]
) -> dict[str, Any]:
    """Omzet per tarief: leeg = uit (zoals het scherm, ADR-0014). Rubrieken alleen aanvullend.
    Andere sleutels blijven."""
    merged = dict(mapping)
    for key in REVENUE_RATE_KEYS:
        if answers.get(key):
            _keep_or_set(merged, key, answers[key])
        else:
            merged.pop(key, None)
    for key in (ONLINE_KEY, *rubrieken):
        _keep_or_set(merged, key, answers.get(key))
    return merged
