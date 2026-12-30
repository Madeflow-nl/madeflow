"""Inrichtingsstekker voor SnelStart (PLAN_BOEKHOUDWIZARD, W3).

Een omhulsel om ``orders/services/providers/snelstart_setup.py``: lijsten, regels en opslaan
blijven daar. Geen verkoopboek; contant zit in het kasdagboek en heeft geen eigen rekening.
Per tarief kiest de bakker alleen de omzetrekening: de btw-soort volgt uit het tarief.

De administratie is gekozen bij het koppelen; deze stekker eist dat er een is, maar bewaart
hem niet zelf. De startdatum staat op de koppeling (``set_books_from``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_card import books_from_options
from orders.services.providers import snelstart_setup
from orders.services.setup_wizard.contract import (
    STEP_ADMINISTRATION,
    STEP_CONNECT,
    STEP_JOURNALS,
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

UNREADABLE = "Je administratie is niet te lezen. Ververs de lijsten of koppel opnieuw."
NO_ADMINISTRATION = "Kies eerst de administratie bij het koppelen."
_RATES = (*snelstart_setup.REQUIRED_RATES, *snelstart_setup.OPTIONAL_RATES)
_ROLES = (
    snelstart_setup.CCV_ROLE,
    *snelstart_setup.PAYMENT_ROLES,
    *snelstart_setup.OPTIONAL_PAYMENT_ROLES,
)


MONEY_INTRO = (
    "Pin, online en de andere uitbetalers krijgen elk een eigen tussenrekening; contant staat "
    "in het kasdagboek. Dan past elke uitbetaling op één rekening en kun je per uitbetaling "
    "afletteren."
)
_SALES = "VerkopenOmzet"
_ONLY = Rule(only_one=True)
_RULES: dict[str, Rule] = {
    "administration": _ONLY,
    "revenue_journal": _ONLY,
    "receipts_journal": _ONLY,
    "revenue_0900": Rule(prefer_kinds=(f"{_SALES}Laag",), words=("laag",)),
    "revenue_2100": Rule(prefer_kinds=(f"{_SALES}Hoog",), words=("hoog",)),
    "revenue_0000": Rule(prefer_kinds=(f"{_SALES}Geen", f"{_SALES}Nul"), words=("nul", "0%")),
    "pay_pin": Rule(words=("pin",)),
    "pay_ccv": Rule(words=("ccv",)),
    "pay_mollie": Rule(words=("mollie", "betaalaanbieder", "online")),
    "pay_bitcoin": Rule(words=("bitcoin",)),
    "tip_account": Rule(words=("fooi",)),
}


def _suffix(rate: str) -> str:
    return rate.replace(".", "")[1:]  # "0.0900" -> "0900"


def _account(row: dict[str, Any]) -> Option:
    return Option(
        id=str(row.get("id") or ""),
        code=str(row.get("code") or ""),
        name=str(row.get("name") or ""),
        kind=str(row.get("function") or ""),
    )


def _admin(config: Any) -> str:
    return str((config.credentials or {}).get("selected_admin_id") or "")


class SnelStartPlug:
    """Wat SnelStart de wizard levert."""

    def login_help(self) -> LoginHelp:
        return LoginHelp(
            links=(
                LoginLink(
                    "Open SnelStart",
                    "https://web.snelstart.nl/",
                    "Heb je al een account? Log daar in.",
                ),
                LoginLink(
                    "Bekijk SnelStart",
                    "https://www.snelstart.nl/",
                    "Nog geen SnelStart? Overleg met je boekhouder.",
                ),
            )
        )

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]:
        state = snelstart_setup.setup_state(config, bitcoin=facts.bitcoin, facts=facts.setup)
        notice = "" if state["has_lists"] else UNREADABLE
        vat = tuple(
            Field(
                f"revenue_{_suffix(row['rate'])}",
                f"Omzetrekening {Decimal(row['rate']) * 100:.0f}%",
                help=f"btw-soort {row['vat_code']}",
                kind=f"vat_accounts:{row['rate']}",
                required=bool(row["required"]),
            )
            for row in state["vat_rows"]
        )
        money = [
            Field(f"pay_{row['role']}", row["label"], help=row["hint"], kind="payment_accounts")
            for row in state["payment_rows"]
        ]
        if state["tip_row"]:
            money.append(
                Field("tip_account", "Fooi", help="Fooi is geen omzet", kind="payment_accounts")
            )
        money += [
            Field(
                f"kasla_{la}",
                f"Kassalade {naam}",
                help="Leeg: hetzelfde kasdagboek als de dagomzet",
                kind="revenue_journals",
                required=False,
            )
            for la, naam in facts.setup.lades
        ]
        if facts.setup.lades:
            money.append(
                Field(
                    "kasla_tussen",
                    "Tussenrekening kassalades",
                    help="Nodig als een kassalade een eigen kasdagboek heeft",
                    kind="payment_accounts",
                    required=False,
                )
            )
        money += _count_fields(facts)
        journal = Field(
            "revenue_journal",
            "Kasdagboek dagomzet",
            help="Contant geld staat in dit kasdagboek",
            kind="revenue_journals",
        )
        receipts = Field(
            "receipts_journal",
            "Memoriaal ontvangsten",
            help="Betalingen op facturen boekt MadeFlow in dit memoriaal",
            kind="receipts_journals",
        )
        return [
            Step(STEP_CONNECT),
            Step(STEP_ADMINISTRATION, (Field("administration", "Administratie", kind="admins"),)),
            Step(STEP_START_DATE, (Field("books_from", "Startdatum", kind="months"),)),
            Step(STEP_JOURNALS, (journal, receipts), notice=notice),
            Step(STEP_REVENUE_VAT, vat, notice=notice),
            Step(STEP_MONEY, tuple(money), notice=notice, intro=MONEY_INTRO),
        ]

    def takes_tip(self) -> bool:
        return True

    def options(self, config: Any, field: Field) -> list[Option]:
        kind, _, rate = field.kind.partition(":")
        if kind == "admins":
            return _admins(config)
        if kind == "months":
            return _months()
        state = snelstart_setup.setup_state(config)
        return _list_options(state, kind, rate) if state["has_lists"] else []

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        rule = _RULES.get(field.key)
        return suggest(self.options(config, field), rule) if rule else None

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        """In de lijst, en geen omzetrekening van een ander tarief; anders 'past niet'."""
        known = option.id in {o.id for o in self.options(config, field)}
        rule = _RULES.get(field.key, Rule())
        other_sales = option.kind.startswith(_SALES) and option.kind not in rule.prefer_kinds
        return known and not (rule.prefer_kinds and other_sales)

    def current(self, config: Any) -> dict[str, Any]:
        setup = snelstart_setup.current_setup(config)
        answers: dict[str, Any] = {"administration": _admin(config)}
        if setup.get("revenue_journal"):
            answers["revenue_journal"] = str(setup["revenue_journal"])
        if setup.get("receipts_journal"):
            answers["receipts_journal"] = str(setup["receipts_journal"])
        for rate, row in (setup.get("vat") or {}).items():
            answers[f"revenue_{_suffix(rate)}"] = str(row.get("revenue_account") or "")
        for role, value in (setup.get("payment_accounts") or {}).items():
            answers[f"pay_{role}"] = str(value)
        tip = setup.get(snelstart_setup.TIP_KEY) or {}
        if tip.get("account"):
            answers["tip_account"] = str(tip["account"])
        for la, value in (setup.get("kasla_journals") or {}).items():
            answers[f"kasla_{la}"] = str(value)
        for key in ("kasla_tussen", "kruisposten_account", "kasverschil_account"):
            if setup.get(key):
                answers[key] = str(setup[key])
        return answers

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]:
        bound = _admin(config)
        if not bound or str(answers.get("administration") or "") != bound:
            return [NO_ADMINISTRATION]
        if not snelstart_setup.setup_state(config)["has_lists"]:
            return [UNREADABLE]
        return snelstart_setup.validate_setup(
            config,
            _setup(answers, facts),
            bitcoin=facts.bitcoin,
            facts=facts.setup,
        )

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None:
        """Alles of niets via ``snelstart_setup.save_setup``; een fout bewaart niets."""
        errors = self.validate(config, answers, facts)
        if errors:
            raise AccountingSyncError(" ".join(errors))
        snelstart_setup.save_setup(
            config,
            _setup(answers, facts),
            bitcoin=facts.bitcoin,
            facts=facts.setup,
        )


def _admins(config: Any) -> list[Option]:
    rows = (config.credentials or {}).get("administrations_cache") or []
    return [
        Option(
            id=str(a.get("id") or ""), code=str(a.get("id") or ""), name=str(a.get("naam") or "")
        )
        for a in rows
    ]


def _months() -> list[Option]:
    return [
        Option(id=d.isoformat(), code=d.isoformat(), name=d.strftime("%m-%Y"))
        for d in books_from_options(timezone.localdate())
    ]


def _list_options(state: dict[str, Any], kind: str, rate: str) -> list[Option]:
    """Keuzes uit de opgehaalde lijsten van SnelStart, zoals de inrichtkaart ze toont."""
    if kind == "vat_accounts":
        row: dict[str, Any] = next((r for r in state["vat_rows"] if r["rate"] == rate), {})
        return [_account(a) for a in row.get("accounts", [])]
    if kind == "payment_accounts":
        return [_account(a) for a in state["payment_accounts"]]
    if kind in ("revenue_journals", "receipts_journals"):
        return [
            Option(id=j["code"], code=str(j.get("number") or ""), name=j["name"], kind=j["kind"])
            for j in state[kind]
        ]
    return []


def _count_fields(facts: PlugFacts) -> list[Field]:
    """Kastelling (PLAN_KASLADES 6): optioneel en zonder voorstel; leeg = geen tellingen boeken."""
    return [
        Field(
            "kruisposten_account",
            "Afdracht naar de bank",
            help="Na elke kastelling; meestal kruisposten. Leeg: MadeFlow boekt geen tellingen",
            kind="payment_accounts",
            required=False,
        ),
        Field(
            "kasverschil_account",
            "Kasverschillen",
            help="Verschil tussen geteld en verwacht",
            kind="payment_accounts",
            required=False,
        ),
    ]


def _setup(answers: dict[str, Any], facts: PlugFacts) -> dict[str, Any]:
    """De platte antwoorden in de vorm van ``snelstart_setup``; fooi-rubriek uit de feiten."""

    def get(key: str) -> str:
        return str(answers.get(key) or "")

    setup: dict[str, Any] = {
        "revenue_journal": get("revenue_journal"),
        "receipts_journal": get("receipts_journal"),
        "vat": {
            rate: {"revenue_account": get(f"revenue_{_suffix(rate)}")}
            for rate in _RATES
            if get(f"revenue_{_suffix(rate)}")
        },
        "payment_accounts": {role: get(f"pay_{role}") for role in _ROLES if get(f"pay_{role}")},
        # Altijd meesturen: save_setup schrijft de hele inrichting opnieuw, ook dit deel.
        "kasla": {la: get(f"kasla_{la}") for la, _naam in facts.setup.lades if get(f"kasla_{la}")},
        "kasla_tussen": get("kasla_tussen"),
        "kruisposten_account": get("kruisposten_account"),
        "kasverschil_account": get("kasverschil_account"),
    }
    if get("tip_account"):
        setup[snelstart_setup.TIP_KEY] = {
            "category": facts.setup.tip_category,
            "account": get("tip_account"),
        }
    return setup
