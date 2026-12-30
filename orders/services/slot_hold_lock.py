"""Serialiseer samengestelde hold-mutaties per tenant zonder cache-locklease.

Productie gebruikt PostgreSQL: een transactionele advisory lock blijft geldig
tot de transactie eindigt en kan niet verlopen onder een nog lopende schrijver.
Lokale SQLite/LocMem-tests gebruiken een procesmutex. Dat is geen garantie
voor een gedeelde SQLite-cache tussen meerdere processen.
"""

from collections.abc import Callable
from functools import wraps
from threading import RLock
from typing import cast

from django.db import connection, transaction

from core.models import Tenant

_local_lock = RLock()
_LOCK_NAMESPACE = 1397509972  # SLOT; los van bestaande advisory-lock namespaces.


def serialized_hold[
    **P, T
](function: Callable[P, T],) -> Callable[P, T]:
    """Bescherm claim, verlenging, release en opruiming met dezelfde mutex."""

    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        tenant = cast(Tenant, args[0] if args else kwargs["tenant"])
        if connection.vendor == "postgresql":
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(%s, %s)", [_LOCK_NAMESPACE, tenant.pk]
                    )
                return function(*args, **kwargs)
        with _local_lock:
            return function(*args, **kwargs)

    return wrapped
