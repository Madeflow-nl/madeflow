"""
Test settings for CI and local test runs.

Import base settings and apply minimal overrides for:
- speed (fast password hasher)
- isolation (locmem email + cache)
- less noise (quiet logging)
- stable host handling (ensure testserver is allowed)
"""

from __future__ import annotations

import os
from typing import Any

# CI/test environments need a SECRET_KEY - use a test-only default
if not os.environ.get("SECRET_KEY"):
    os.environ["SECRET_KEY"] = "test-secret-key-for-ci-only-not-for-production"

from .base import *  # noqa: F401,F403
from .base import env

# If DATABASE_URL is provided (e.g. docker-test-pg), prefer it over any .env defaults.
# This keeps the default test workflow unchanged unless DATABASE_URL is explicitly set.
if os.environ.get("DATABASE_URL"):
    DATABASES = {"default": env.db("DATABASE_URL")}
    DATABASES = with_token_alias(DATABASES)  # noqa: F405

# Een losse verbinding ziet de nog niet vastgelegde gegevens van een TestCase niet: in tests
# ververst het Exact-token over ``default``. Het losse committen toetst
# orders/tests_services_exact_token_chain.py (EchteTransactieTests) apart.
EXACT_TOKENS_ON_DEFAULT = True
# ``tokens`` wijst in tests naar de testdatabase van ``default`` (eigen verbinding), nooit naar
# de lokale db.sqlite3.
DATABASES["tokens"]["TEST"] = {"MIRROR": "default"}  # noqa: F405

# --- Speed / determinism ------------------------------------------------------

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
BAKERY_NOTIFICATION_EMAIL = "bakker@test.nl"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

# Bewaar de gemigreerde SQLite-testdatabase tussen runs (sleutel = inhoud van alle migraties).
# Scheelt ~90 s per run. Uitzetten: MADEFLOW_TESTDB_CACHE=off. Zie bakery_backoffice/test_runner.py.
TEST_RUNNER = "bakery_backoffice.test_runner.CachedMigrationsRunner"

# Disable rate limiting in tests to prevent test isolation issues
RATELIMIT_ENABLE = False

# Disable the HIBP pwned-password check in tests: no external network calls,
# keeps the suite fast and deterministic. Tests that exercise the validator
# re-enable it via @override_settings(PWNED_PASSWORD_CHECK_ENABLED=True).
PWNED_PASSWORD_CHECK_ENABLED = False

# Disable TOTP-enforcement in tests: existing backoffice tests log in as staff and
# expect 200, not a 2FA-gate redirect. The enforcement tests re-enable it via
# @override_settings(TOTP_ENFORCEMENT_ENABLED=True).
TOTP_ENFORCEMENT_ENABLED = False

# --- Test media isolation ---------------------------------------------------
# Prevent test uploads from polluting the real media/ directory.
import tempfile  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

MEDIA_ROOT = _Path(tempfile.mkdtemp(prefix="madeflow_test_media_"))


# --- Allow Django test client default host -----------------------------------

ALLOWED_HOSTS = list(globals().get("ALLOWED_HOSTS", []))
for host in ("testserver", "localhost", "127.0.0.1", ".test.example.com"):
    if host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(host)


# --- Reduce log noise in tests ------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"null": {"class": "logging.NullHandler"}},
    "root": {"handlers": ["null"], "level": "WARNING"},
    "loggers": {
        "django.request": {"handlers": ["null"], "level": "ERROR", "propagate": False},
        "django.server": {"handlers": ["null"], "level": "ERROR", "propagate": False},
    },
}

# --- PDF-aware assertContains for Django TestCase ---------------------------
# Several legacy tests used assertContains() on the packing slip HTML preview.
# Now that packing slips are PDF-only, we keep the intent of those tests by
# extracting text from PDF responses before doing contains checks.


def _extract_pdf_text_for_tests(pdf_bytes: bytes) -> str:
    # Lazy import to keep test settings resilient if deps change.
    try:
        from pypdf import PdfReader
    except Exception:
        # Fallback: never crash tests due to missing PDF parser.
        try:
            return pdf_bytes.decode("latin-1", errors="ignore")
        except Exception:
            return ""

    try:
        from io import BytesIO

        reader = PdfReader(BytesIO(pdf_bytes))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        # Last resort: don't blow up the suite on parsing quirks.
        try:
            return pdf_bytes.decode("latin-1", errors="ignore")
        except Exception:
            return ""


def _get_simple_test_case() -> type:
    from django.test.testcases import SimpleTestCase as _SimpleTestCase

    return _SimpleTestCase


_ORIG_ASSERT_CONTAINS = _get_simple_test_case().assertContains  # type: ignore[attr-defined]
_ORIG_ASSERT_NOT_CONTAINS = _get_simple_test_case().assertNotContains  # type: ignore[attr-defined]


def _pdf_aware_assert_contains(
    self: Any, response: Any, needle: Any, *args: Any, **kwargs: Any
) -> None:
    import re

    """
    PDF-aware assertContains.

    - Voor PDF responses: extract + normaliseer (PDF text extraction kan woorden breken met \n).
    - Voor non-PDF responses: val terug op de originele Django assertContains (zoals voorheen).
    """

    # Detect content-type (Django HttpResponse)
    content_type = ""
    try:
        content_type = (response.headers.get("Content-Type") or "").lower()
    except Exception:
        content_type = ""
    if not content_type:
        try:
            content_type = (response.get("Content-Type", "") or "").lower()
        except Exception:
            content_type = ""

    is_pdf = "application/pdf" in content_type

    # Non-PDF: delegate to original assertContains if we have it
    if not is_pdf:
        _ORIG_ASSERT_CONTAINS(self, response, needle, *args, **kwargs)
        return

    # PDF branch: mimic the common assertContains defaults
    status_code = kwargs.pop("status_code", 200)
    if status_code is not None:
        self.assertEqual(getattr(response, "status_code", None), status_code)

    count = kwargs.pop("count", None)  # Django supports count=None; we keep that behavior

    pdf_bytes = getattr(response, "content", b"")

    # Extract PDF text (prefer existing helper if present)
    haystack = None
    extract_method = getattr(self, "_extract_pdf_text", None)
    if callable(extract_method):
        haystack = extract_method(pdf_bytes)
    else:
        extract_fn = globals().get("_extract_pdf_text")
        if callable(extract_fn):
            haystack = extract_fn(pdf_bytes)
        else:
            # Last resort fallback (keeps tests running even if helper is missing)
            try:
                from io import BytesIO

                from pypdf import PdfReader

                reader = PdfReader(BytesIO(pdf_bytes))
                haystack = "\n".join((page.extract_text() or "") for page in reader.pages)
            except Exception:
                haystack = ""

    def _normalize_pdf_text(s: str) -> str:
        s = s or ""
        # Join words broken across line breaks: "inc\n l." -> "incl."
        s = re.sub(r"([a-zà-ÿ])\s*\n\s*([a-zà-ÿ])", r"\1\2", s)
        # Collapse all whitespace
        s = re.sub(r"\s+", " ", s).strip()
        return s

    n_needle = _normalize_pdf_text(str(needle))
    n_haystack = _normalize_pdf_text(str(haystack))

    if count is None:
        self.assertIn(n_needle, n_haystack)
    else:
        self.assertEqual(n_haystack.count(n_needle), count)


def _pdf_aware_assert_not_contains(
    self: Any, response: Any, text: Any, status_code: int = 200, html: bool = False, **kwargs: Any
) -> None:
    content_type = response.get("Content-Type", "")
    if "application/pdf" in content_type:
        self.assertEqual(response.status_code, status_code)
        haystack = _extract_pdf_text_for_tests(response.content)
        needle = str(text)
        self.assertNotIn(needle, haystack)
        return

    _ORIG_ASSERT_NOT_CONTAINS(self, response, text, status_code=status_code, html=html, **kwargs)


_STC = _get_simple_test_case()
_STC.assertContains = _pdf_aware_assert_contains  # type: ignore[attr-defined]
_STC.assertNotContains = _pdf_aware_assert_not_contains  # type: ignore[attr-defined]

VERVOERDER_NEP_TOEGESTAAN = True
