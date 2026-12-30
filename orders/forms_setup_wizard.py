"""Forms van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W7).

Zonder request of gebruiker, zodat de boekhouderpagina (W9) dezelfde Forms gebruikt.
"""

from __future__ import annotations

from typing import Any

from django import forms

from core.email_fields import StrictEmailField
from orders.services.setup_wizard.contract import (
    ROUTE_ACCOUNTANT,
    ROUTE_SELF,
    Option,
    SetupPlug,
    Step,
    Suggestion,
)
from orders.services.setup_wizard.registry import info_for, packages


class StepQueryForm(forms.Form):
    """``?step=N`` in de adresbalk; ongeldig of leeg geeft de eerste open stap."""

    step = forms.IntegerField(min_value=1, required=False)


class PackageForm(forms.Form):
    """Stap 1: met welk pakket werkt de bakker. Alleen pakketten met een stekker."""

    package = forms.ChoiceField(error_messages={"required": "Kies je boekhoudpakket."})
    route = forms.ChoiceField(
        choices=[(ROUTE_ACCOUNTANT, ROUTE_ACCOUNTANT), (ROUTE_SELF, ROUTE_SELF)], required=False
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["package"]
        assert isinstance(field, forms.ChoiceField)
        field.choices = [(name, info_for(name).title) for name in packages()]


class RouteForm(forms.Form):
    """Wisselen wie het invult; ``kind`` is de stap waar de eigenaar daarna heen wil."""

    route = forms.ChoiceField(
        choices=[(ROUTE_ACCOUNTANT, ROUTE_ACCOUNTANT), (ROUTE_SELF, ROUTE_SELF)]
    )
    kind = forms.CharField(max_length=30, required=False)


class AccountantCodeForm(forms.Form):
    """De code uit de mail, op het vaste adres (keuze eigenaar 2 dec 2026: geen link in de mail)."""

    code = forms.CharField(max_length=30)


class AccountantChoiceForm(forms.Form):
    """De boekhouder kiest de administratie (V6d); alleen uit de lijst die zijn browser kreeg."""

    division = forms.ChoiceField(label="Administratie")

    def __init__(self, *args: Any, choices: list[dict[str, str]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["division"]
        assert isinstance(field, forms.ChoiceField)
        field.choices = [(c["code"], f"{c['name'] or c['code']} ({c['code']})") for c in choices]


class ApproveAdministrationForm(forms.Form):
    """De eigenaar bevestigt de administratie die de boekhouder koppelde (V6e)."""

    mine = forms.BooleanField(
        label="Dit is mijn administratie",
        error_messages={"required": "Vink aan dat dit jouw administratie is."},
    )
    # Wat op de kaart stond: is het intussen een andere administratie, dan geldt het vinkje niet.
    administration = forms.CharField(max_length=300)


class RightsRequestForm(forms.Form):
    """Stuur je boekhouder de vraag om ontbrekende rechten (2 dec 2026)."""

    email = StrictEmailField(
        label="E-mailadres van je boekhouder",
        error_messages={"required": "Vul het e-mailadres van je boekhouder in."},
    )


class AccountantInviteForm(forms.Form):
    """Laat je boekhouder dit invullen: adres en welke stappen (W9a)."""

    email = StrictEmailField(
        label="E-mailadres van je boekhouder",
        error_messages={"required": "Vul het e-mailadres van je boekhouder in."},
    )
    steps = forms.MultipleChoiceField(
        label="Welke stappen vult je boekhouder in?",
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Kies minstens één stap."},
    )

    def __init__(self, *args: Any, choices: list[tuple[str, str]], **kwargs: Any) -> None:
        kwargs.setdefault("initial", {"steps": [kind for kind, _label in choices]})
        super().__init__(*args, **kwargs)
        field = self.fields["steps"]
        assert isinstance(field, forms.MultipleChoiceField)
        field.choices = choices


class MoneySwitchForm(forms.Form):
    """Geldstap (W8): fooi of bitcoin aan- of uitzetten. Uitzetten vraagt een bevestiging."""

    TIP_ON, TIP_OFF, BITCOIN_ON, BITCOIN_OFF = "tip_on", "tip_off", "bitcoin_on", "bitcoin_off"
    switch = forms.ChoiceField(
        choices=[
            (TIP_ON, "Fooi aan"),
            (TIP_OFF, "Fooi uit"),
            (BITCOIN_ON, "Bitcoin aan"),
            (BITCOIN_OFF, "Bitcoin uit"),
        ]
    )
    confirm = forms.BooleanField(required=False)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("switch") in (self.TIP_OFF, self.BITCOIN_OFF) and not data.get("confirm"):
            raise forms.ValidationError("Vink aan dat je het echt wilt uitzetten.")
        return data


class AccountantActionForm(forms.Form):
    """Boekhouderpagina (W9b): tussendoor bewaren of klaar en terugsturen."""

    SAVE = "save"
    FINISH = "finish"
    action = forms.ChoiceField(choices=[(SAVE, "Tussendoor bewaren"), (FINISH, "Klaar")])


def _label(option: Option) -> str:
    """Rekeningen met nummer ervoor; waar het nummer de sleutel is alleen de naam."""
    if option.code and option.code != option.id:
        return f"{option.code} {option.name}".strip()
    return option.name or option.id


class StepForm(forms.Form):
    """Stap 3 en verder: één keuze per vraag van de stekker (``Step.fields``).

    Keuzes en voorstel komen van de stekker. "Past niet" is een waarschuwing; de harde controle
    zit in ``confirm_draft``. Een antwoord gaat voor het voorstel.
    """

    def __init__(
        self,
        data: Any = None,
        *,
        plug: SetupPlug,
        config: Any,
        step: Step,
        answers: dict[str, str],
    ) -> None:
        super().__init__(data)
        self.plug, self.config, self.step = plug, config, step
        self.options: dict[str, dict[str, Option]] = {}
        self.suggestions: dict[str, Suggestion] = {}
        for item in step.fields:
            options = plug.options(config, item)
            self.options[item.key] = {o.id: o for o in options}
            answer = str(answers.get(item.key) or "")
            suggestion = None if answer else plug.suggest(config, item)
            if suggestion is not None:
                self.suggestions[item.key] = suggestion
            self.fields[item.key] = forms.ChoiceField(
                label=item.label,
                help_text=item.help,
                required=item.required,
                choices=[("", "Kies…"), *((o.id, _label(o)) for o in options)],
                initial=answer or (suggestion.option_id if suggestion else ""),
                error_messages={
                    "required": "Maak een keuze.",
                    "invalid_choice": "Kies uit de lijst.",
                },
            )

    @property
    def complete(self) -> bool:
        """Elke verplichte vraag heeft een keuze uit de lijst (een stap om alleen te bevestigen)."""
        rows = zip(self.rows(), self.step.fields, strict=True)
        return all(row["option"] for row, item in rows if item.required)

    def rows(self) -> list[dict[str, Any]]:
        """Per vraag het veld, de gekozen optie, het voorstel (zolang dat staat) en 'past niet'."""
        rows: list[dict[str, Any]] = []
        for item in self.step.fields:
            value = str(self[item.key].value() or "")
            option = self.options[item.key].get(value)
            suggestion = self.suggestions.get(item.key)
            rows.append(
                {
                    "field": self[item.key],
                    "option": option,
                    "suggestion": (
                        suggestion if suggestion and suggestion.option_id == value else None
                    ),
                    "misfit": option is not None and not self.plug.fits(self.config, item, option),
                }
            )
        return rows
