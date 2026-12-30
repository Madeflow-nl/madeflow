"""Inrichtingsstekker voor Exact Online (PLAN_BOEKHOUDWIZARD, W2).

Een omhulsel om ``orders/services/providers/exact_setup.py``: lijsten, regels en opslaan
blijven daar. De keuzelijsten zijn precies wat de inrichtkaart toont (geldrekening: alles
behalve kas en bank); de rekeningsoorten van Exact sturen pas het voorstel (W5).

De administratie is gekozen bij het koppelen (``exact_connect``) en de startdatum staat op de
koppeling (``set_books_from``); deze stekker vraagt ze wel, maar bewaart ze niet zelf.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_card import books_from_options
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_client as client
from orders.services.providers import exact_rights, exact_setup
from orders.services.setup_wizard.contract import (
    STEP_ADMINISTRATION,
    STEP_CONNECT,
    STEP_JOURNALS,
    STEP_MONEY,
    STEP_REVENUE_VAT,
    STEP_START_DATE,
    Field,
    LoginHelp,
    Option,
    PlugFacts,
    RightsHelp,
    RightsReport,
    Step,
    Suggestion,
)
from orders.services.setup_wizard.suggest import Rule, fits_kind, suggest

UNREADABLE = "Je administratie is niet te lezen. Ververs de lijsten of koppel opnieuw."
PERIODS = "financial/FinancialPeriods"
MONEY_INTRO = (
    "Kies per betaalwijze de rekening waar het geld staat tot het op je bank komt. Geef je "
    "pinaanbieder en Mollie elk een eigen rekening: dan past elke uitbetaling op de bank precies "
    "bij één rekening en kun je hem daar afletteren."
)
# De boekhouder (Ventoso, 7 dec 2026): de kassadag hoort in het kasboek, zoals bij elke
# andere kassakoppeling (PLAN_EXACT_KASBOEK).
JOURNALS_INTRO = (
    "MadeFlow boekt elke kassadag als één kasboeking in je kasboek. Het contante geld blijft op de "
    "kas staan; pin, online en cadeaubonnen gaan in dezelfde boeking naar hun eigen rekening. "
    "Telt de bakkerij de kassalade, dan boekt MadeFlow de afdracht naar de bank en een eventueel "
    "kasverschil ook in het kasboek. Exact kiest de boekstuknummers, dus je eigen kasboekingen "
    "lopen gewoon door."
)
# Keuze 7 dec 2026 (3a): MadeFlow legt geen uitgaven uit de kassalade vast. Wat de bakkerij
# contant betaalt, ziet de telling als tekort; de boekhouder boekt het daarna over.
CASH_EXPENSE = (
    "Betaal je iets contant uit de kassalade, boek die uitgave dan niet zelf in het kasboek: "
    "MadeFlow ziet hem bij de volgende telling als kastekort en boekt dat op kasverschillen. Boek "
    "het bedrag daarna met een memoriaal over van kasverschillen naar de kostenrekening (met btw "
    "als die erop zit). Boek je hem toch in het kasboek, dan gaat hij er twee keer af."
)
_RATES = (*exact_setup.REQUIRED_RATES, *exact_setup.OPTIONAL_RATES)
# Alleen om de lijst van toegestane fooi-codes op te vragen; de rubriek doet daar niets mee.
_TIP_PROBE = SetupFacts(tip_category="fooi")

# Rekeningsoorten van Exact (GLAccount Type): 110 omzet; 14 creditcard, 16 betaaldiensten,
# 26 vooruitbetaald, 27 nog te betalen, 90 algemeen; 25 schulden aan personeel.
_REVENUE = ("110",)
_MONEY = ("14", "16", "26", "27", "90")
_TIP = ("25", "26", "27", "90")
_ONLY = Rule(only_one=True)
_RULES: dict[str, Rule] = {
    # Alleen kasboeken staan in de lijst; heeft de klant er één, dan is dat het voorstel.
    "revenue_journal": _ONLY,
    "sales_journal": _ONLY,
    "vat_code_0900": _ONLY,
    "vat_code_2100": _ONLY,
    "vat_code_0000": _ONLY,
    "revenue_0900": Rule(codes=("8010",), words=("laag",), kinds=_REVENUE),
    "revenue_2100": Rule(codes=("8000",), words=("hoog",), kinds=_REVENUE),
    "revenue_0000": Rule(codes=("8020",), words=("nul", "0%"), kinds=_REVENUE),
    "pay_pin": Rule(words=("pin",), kinds=_MONEY),
    "pay_ccv": Rule(words=("ccv",), kinds=_MONEY),
    "pay_mollie": Rule(words=("betaalaanbieder", "mollie"), kinds=_MONEY),
    "pay_bitcoin": Rule(words=("bitcoin",), kinds=_MONEY),
    "tip_account": Rule(words=("fooi",), kinds=_TIP),
    "tip_vat_code": _ONLY,
}


def _suffix(rate: str) -> str:
    return rate.replace(".", "")[1:]  # "0.0900" -> "0900"


def _pct(rate: str) -> str:
    return f"{Decimal(rate) * 100:.0f}%"


def _option(row: dict[str, Any], id_key: str = "code") -> Option:
    return Option(
        id=str(row.get(id_key) or ""),
        code=str(row.get("code") or ""),
        name=str(row.get("name") or ""),
        kind=str(row.get("type") or ""),
    )


class ExactPlug:
    """Wat Exact Online de wizard levert."""

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]:
        state = exact_setup.setup_state(config, bitcoin=facts.bitcoin, facts=facts.setup)
        notice = "" if state["has_lists"] else UNREADABLE
        vat_fields: list[Field] = []
        for row in state["vat_rows"]:
            rate, pct = row["rate"], _pct(row["rate"])
            required = bool(row["required"])
            if not required:
                # de boekhouder (4 dec 2026) vulde een 0%-rij die Ventoso niet nodig had, met "verlegd
                # binnen de EU": een vraag die er niet hoeft te zijn, wordt geraden.
                continue
            vat_fields += [
                Field(
                    f"vat_code_{_suffix(rate)}",
                    f"Btw-code {pct}",
                    kind=f"vat_codes:{rate}",
                    required=required,
                ),
                Field(
                    f"revenue_{_suffix(rate)}",
                    f"Omzetrekening {pct}",
                    kind="revenue_accounts",
                    required=required,
                ),
            ]
        money = [
            Field(f"pay_{row['role']}", row["label"], help=row["hint"], kind="payment_accounts")
            for row in state["payment_rows"]
        ]
        if state["tip_row"]:
            money += [
                Field(
                    "tip_account",
                    "Fooi",
                    help="Fooi is geen omzet. Kies de rekening waar fooi staat tot je het uitkeert.",
                    kind="payment_accounts",
                ),
                Field("tip_vat_code", "Btw-code fooi", kind="tip_codes", required=False),
            ]
        # Geen rekening per kassalade: alle lades staan in één kasboek (keuze 7 dec 2026).
        money += _count_fields()
        return [
            Step(STEP_CONNECT),
            Step(STEP_ADMINISTRATION, (Field("division", "Administratie", kind="divisions"),)),
            Step(
                STEP_START_DATE,
                (
                    Field(
                        "books_from",
                        "Startdatum",
                        help=(
                            "De eerste maand die MadeFlow boekt. Wat het oude kassasysteem nog "
                            "boekt, hoort er niet bij: anders staat de omzet dubbel."
                        ),
                        kind="months",
                    ),
                ),
            ),
            Step(
                STEP_JOURNALS,
                (
                    Field(
                        "revenue_journal",
                        "Kasboek",
                        help=(
                            "Het kasboek van de winkel. Het contante geld staat op de rekening van "
                            "dit kasboek; die rekening kies je hieronder dus niet nog eens."
                        ),
                        kind="revenue_journals",
                    ),
                    Field("sales_journal", "Verkoopboek", kind="sales_journals"),
                ),
                notice=notice,
                intro=JOURNALS_INTRO,
            ),
            Step(STEP_REVENUE_VAT, tuple(vat_fields), notice=notice),
            Step(STEP_MONEY, tuple(money), notice=notice, intro=MONEY_INTRO),
        ]

    def options(self, config: Any, field: Field) -> list[Option]:
        kind, _, rate = field.kind.partition(":")
        if kind == "divisions":
            return _divisions(config)
        if kind == "months":
            return [
                Option(id=d.isoformat(), code=d.isoformat(), name=d.strftime("%m-%Y"))
                for d in _months(config)
            ]
        state = exact_setup.setup_state(config)
        if not state["has_lists"]:
            return []
        if kind == "vat_codes":
            row = next((r for r in state["vat_rows"] if r["rate"] == rate), None)
            return [_option(c) for c in (row or {}).get("codes", [])]
        if kind == "tip_codes":
            tip_state = exact_setup.setup_state(config, facts=_TIP_PROBE)
            return [_option(c) for c in tip_state["tip_row"]["codes"]]
        if kind in ("revenue_accounts", "payment_accounts"):
            return [_option(a, "id") for a in state[kind]]
        if kind in ("revenue_journals", "sales_journals"):
            return [_option(j) for j in state[kind]]
        return []

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        rule = _RULES.get(field.key)
        if not rule:
            return None
        # Alleen wat past: bij Ventoso stelde "laag" de btw-rekening 18150 voor als omzetrekening
        # en keurde dat voorstel daarna zelf af (4 dec 2026).
        options = [o for o in self.options(config, field) if fits_kind(o, rule)]
        return suggest(options, rule)

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        """In de lijst en van een soort die bij de vraag hoort; anders 'past niet'."""
        known = option.id in {o.id for o in self.options(config, field)}
        return known and fits_kind(option, _RULES.get(field.key, Rule()))

    def current(self, config: Any) -> dict[str, Any]:
        setup = exact_setup.current_setup(config)
        answers: dict[str, Any] = {
            "division": str((config.credentials or {}).get("division") or "")
        }
        for key in ("revenue_journal", "sales_journal"):
            if setup.get(key):
                answers[key] = str(setup[key])
        for rate, row in (setup.get("vat") or {}).items():
            answers[f"vat_code_{_suffix(rate)}"] = str(row.get("vat_code") or "")
            answers[f"revenue_{_suffix(rate)}"] = str(row.get("revenue_account") or "")
        for role, value in (setup.get("payment_accounts") or {}).items():
            answers[f"pay_{role}"] = str(value)
        tip = setup.get(exact_setup.TIP_KEY) or {}
        for key in ("account", "vat_code"):
            if tip.get(key):
                answers[f"tip_{key}"] = str(tip[key])
        for key in ("kruisposten_account", "kasverschil_account"):
            if setup.get(key):
                answers[key] = str(setup[key])
        return answers

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]:
        if not exact_setup.setup_state(config)["has_lists"]:
            return [UNREADABLE]
        errors: list[str] = []
        bound = str((config.credentials or {}).get("division") or "")
        if not bound or str(answers.get("division") or "") != bound:
            errors.append(
                "Kies de administratie bij het koppelen; deze hoort niet bij je koppeling."
            )
        errors += _start_errors(config, answers)
        return errors + exact_setup.validate_setup(
            config,
            _setup(answers, facts),
            bitcoin=facts.bitcoin,
            facts=facts.setup,
        )

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None:
        """Alles of niets via ``exact_setup.save_setup``; een fout bewaart niets."""
        errors = self.validate(config, answers, facts)
        if errors:
            raise AccountingSyncError(" ".join(errors))
        exact_setup.save_setup(
            config,
            _setup(answers, facts),
            bitcoin=facts.bitcoin,
            facts=facts.setup,
        )

    def check_rights(self, config: Any) -> RightsReport:
        """Vraag Exact welke rechten de gekoppelde gebruiker mist (W2b) en bewaar het."""
        return exact_rights.check_rights(config)

    def rights(self, config: Any) -> RightsReport | None:
        return exact_rights.stored_rights(config)

    def rights_help(self, report: RightsReport) -> RightsHelp:
        return exact_rights.rights_help(report)

    def login_help(self) -> LoginHelp:
        return exact_rights.LOGIN_HELP

    def authorize_url(self, tenant: Any, return_to: str, invite_id: int, secret: str) -> str:
        from orders.services.accounting_oauth import build_accounting_authorize_url

        return build_accounting_authorize_url(
            tenant, "exact", return_to, user_id=None, guest=(invite_id, secret)
        )

    def connect(self, config: Any, code: str, request: Any) -> bool:
        """Inwisselen en koppelen zonder gebruiker; daarna de rechten als de administratie vastligt."""
        from orders.views.accounting_oauth import connect_exact, exchange_exact_code

        config.provider = "exact"
        activated = connect_exact(config, exchange_exact_code(code), actor=None, request=request)
        if activated:
            config.save()
            exact_rights.check_rights_after_connect(config)
        return activated

    def administration_label(self, config: Any) -> str:
        creds = config.credentials or {}
        code, name = str(creds.get("division") or ""), str(creds.get("division_name") or "")
        return f"{name} ({code})" if name and code else name or code

    def take_choices(self, config: Any) -> list[dict[str, str]]:
        creds = config.credentials or {}
        return list(creds.pop("divisions", None) or [])

    def choose(self, config: Any, code: str, choices: list[dict[str, str]], request: Any) -> None:
        from orders.services.exact_connect import choose_division
        from orders.views.accounting_oauth import load_exact_ledgers

        choose_division(config, code, actor=None, request=request, choices=choices)
        load_exact_ledgers(config.tenant, config)
        config.save(update_fields=["credentials", "updated_at"])
        exact_rights.check_rights_after_connect(config)

    def takes_tip(self) -> bool:
        return True

    def checklist(self, config: Any, answers: dict[str, str], books_from: date | None) -> list[str]:
        """Wat de boekhouder in Exact doet (de boekhouder 1 en 7 dec, supportantwoord Exact 1 dec).

        ``answers``: de inrichting zoals de wizard hem nu heeft, concept vóór de opgeslagen
        inrichting. Bij de eerste inrichting staat de afdracht alleen in het concept; de lijst
        moet zeggen wat MadeFlow na Opslaan en starten doet (koude blik 7 dec 2026).
        """
        rights = sorted(set(exact_rights.LABELS.values()))
        year = f" ({books_from.year})" if books_from else ""
        if answers.get("kruisposten_account"):
            cash = [
                "Contant staat in het kasboek. Na elke telling van de kassalade boekt MadeFlow het "
                "getelde geld uit het kasboek naar de rekening voor afdracht naar de bank; boek "
                "die afdracht niet zelf, maar letter de bijschrijving op de bank daartegen af."
            ]
            if answers.get("kasverschil_account"):
                cash.append(CASH_EXPENSE)
        else:
            cash = [
                "Contant staat in het kasboek. MadeFlow boekt geen tellingen: breng je het naar de "
                "bank, boek die afdracht dan zelf in het kasboek. Contante uitgaven uit de "
                "kassalade boek je ook zelf in het kasboek."
            ]
        return [
            "Geef de Exact-gebruiker van de koppeling deze rechten: " + ", ".join(rights) + ".",
            f"Maak het boekjaar van de startdatum aan{year}; zonder boekjaar weigert Exact de "
            "boeking.",
            "Verwerk de boekingen van MadeFlow regelmatig (Financieel > Boekingen en "
            "grootboekrekeningen > Boekingen > Verwerken). Onverwerkte boekingen tellen niet mee "
            "in de btw-aangifte; via de API kan MadeFlow ze niet zelf verwerken.",
            "MadeFlow zet de dagomzet, de ontvangsten op facturen en de kastellingen in je kasboek, "
            "met een kenmerk als [MF 12] in de omschrijving. Wijzig of verwijder die boekingen niet: "
            "MadeFlow vindt ze terug op dat kenmerk.",
            *cash,
            "Letter af op de tussenrekeningen: elke uitbetaling van de pinaanbieder of Mollie "
            "tegen de dagen waaruit hij bestaat.",
        ]

    def year_missing(self, config: Any, day: date) -> str:
        """Zonder boekjaar weigert Exact de boeking ("Verplicht: Boekjaar", proef 30 nov)."""
        when = f"datetime'{day.isoformat()}'"
        path = f"{PERIODS}?$filter=StartDate le {when} and EndDate ge {when}&$select=FinYear"
        try:
            rows = client.get_rows_or_no_access(config, path, f"{PERIODS}?$select=FinYear")
        except AccountingSyncError:
            return (
                f"MadeFlow kon de boekjaren in Exact niet lezen. Kijk zelf of boekjaar "
                f"{day.year} bestaat."
            )
        if rows:
            return ""
        return (
            f"Boekjaar {day.year} bestaat nog niet in Exact. Maak het aan vóór de eerste "
            f"boeking op {day.strftime('%d-%m-%Y')}, anders weigert Exact die."
        )


def _divisions(config: Any) -> list[Option]:
    """De administraties van de koppeling; na het koppelen soms alleen de gekozen."""
    creds = config.credentials or {}
    rows = list(creds.get("divisions") or [])
    bound = str(creds.get("division") or "")
    if bound and not any(str(d.get("code") or "") == bound for d in rows):
        rows.append({"code": bound, "name": str(creds.get("division_name") or "")})
    return [_division(str(d.get("code") or ""), str(d.get("name") or "")) for d in rows]


def _division(code: str, name: str) -> Option:
    """Naam met nummer, zoals op de bevestigkaart: "Proefadministratie (4645653)" (proef op test 4 dec 2026)."""
    shown = f"{name} ({code})" if name and name != code else code
    return Option(id=code, code=code, name=shown)


def _count_fields() -> list[Field]:
    """Kastelling (PLAN_KASLADES 6): optioneel en zonder voorstel; leeg = geen tellingen boeken."""
    return [
        Field(
            "kruisposten_account",
            "Afdracht naar de bank",
            help=(
                "Alleen als MadeFlow ook het tellen van de kassalade boekt. Voorbeeld: je telt 300 "
                "euro en brengt dat naar de bank. MadeFlow boekt dan 300 euro uit het kasboek naar "
                "deze rekening, meestal kruisposten; de storting op de bank letter je daartegen "
                "af. Leeg: MadeFlow boekt geen tellingen; telt de bakkerij de kassalade in MadeFlow, "
                "dan blijven die wachten tot hier een rekening staat."
            ),
            kind="payment_accounts",
            required=False,
        ),
        Field(
            "kasverschil_account",
            "Kasverschillen",
            help=(
                "Alleen samen met afdracht naar de bank. Hier komt het verschil als er meer of "
                "minder in de kassalade zit dan verwacht. " + CASH_EXPENSE
            ),
            kind="payment_accounts",
            required=False,
        ),
    ]


def _months(config: Any) -> list[date]:
    """Vanaf deze maand; een eerdere startdatum alleen als de koppeling die al heeft.

    de boekhouder koos 4 dec 2026 12-2025 voor een start in januari 2027: dan boekt MadeFlow maanden die
    het oude kassasysteem ook boekte.
    """
    today = timezone.localdate()
    first = today.replace(day=1)
    months = [d for d in books_from_options(today) if d >= first]
    current = getattr(config, "books_from", None)
    if current and current < first:
        months.insert(0, current)
    return months


def _start_errors(config: Any, answers: dict[str, Any]) -> list[str]:
    value = str(answers.get("books_from") or "")
    if not value or value in {d.isoformat() for d in _months(config)}:
        return []
    return ["Kies een startdatum vanaf deze maand; eerdere maanden boekt je oude systeem al."]


def _setup(answers: dict[str, Any], facts: PlugFacts) -> dict[str, Any]:
    """De platte antwoorden van de wizard in de vorm van ``exact_setup``.

    De fooi-rubriek komt van de fooi-knop van dit moment (zoals ``save_setup`` doet), niet uit
    het formulier; anders zou de controle vooraf elke fooi-keuze afkeuren.
    """

    def get(key: str) -> str:
        return str(answers.get(key) or "")

    vat = {
        rate: {
            "vat_code": get(f"vat_code_{_suffix(rate)}"),
            "revenue_account": get(f"revenue_{_suffix(rate)}"),
        }
        for rate in _RATES
        if (rate in exact_setup.REQUIRED_RATES or facts.setup.zero_rate)
        and (get(f"vat_code_{_suffix(rate)}") or get(f"revenue_{_suffix(rate)}"))
    }
    # De cadeaubon-rekening ontbrak hier: de wizard vroeg hem wel, maar gaf hem niet door, en
    # Opslaan en starten weigerde (Ventoso, 4 dec 2026).
    roles = (
        *exact_setup.PAYMENT_ROLES,
        exact_setup.CCV_ROLE,
        exact_setup.VOUCHER_ROLE,
        *exact_setup.OPTIONAL_PAYMENT_ROLES,
    )
    setup: dict[str, Any] = {
        "revenue_journal": get("revenue_journal"),
        "sales_journal": get("sales_journal"),
        "vat": vat,
        "payment_accounts": {role: get(f"pay_{role}") for role in roles if get(f"pay_{role}")},
        "kruisposten_account": get("kruisposten_account"),
        "kasverschil_account": get("kasverschil_account"),
    }
    if get("tip_account") or get("tip_vat_code"):
        setup[exact_setup.TIP_KEY] = {
            "category": facts.setup.tip_category,
            "account": get("tip_account"),
            "vat_code": get("tip_vat_code"),
        }
    return setup
