"""Buitendeur voor "Verschil terugstorten" op de orderdetail.

Het enige veld is het bedrag dat de bakker in beeld had. De service rekent het
verschil zelf opnieuw uit en weigert als het afwijkt; dit formulier valideert
alleen de vorm (positief, twee decimalen).
"""

from __future__ import annotations

from decimal import Decimal

from django import forms


class RefundDifferenceForm(forms.Form):
    bedrag = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
