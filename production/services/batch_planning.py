"""Pure planning van een stuks-vraag naar volledige receptbatches.

De batchtelling kent bewust geen gewicht. Een normale afronding tussen het
afgeleide receptgewicht en het productgewicht mag een volle batch nooit naar
een extra batch duwen.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BatchPlan:
    """Aantal te maken batches en het bijbehorende geplande aantal stuks."""

    batch_count: int
    planned_quantity: int


def plan_batches(*, required_quantity: int, batch_size: int) -> BatchPlan:
    """Rond een positieve stuks-vraag omhoog naar volledige batches.

    Beide invoeren moeten positief zijn. Er is geen gewichtsfallback: callers
    moeten de opgeslagen batchopbrengst als ``batch_size`` aanleveren.
    """
    if required_quantity < 1:
        raise ValueError("required_quantity moet minimaal 1 zijn")
    if batch_size < 1:
        raise ValueError("batch_size moet minimaal 1 zijn")

    quotient, remainder = divmod(required_quantity, batch_size)
    batch_count = quotient + bool(remainder)
    return BatchPlan(
        batch_count=batch_count,
        planned_quantity=batch_count * batch_size,
    )
