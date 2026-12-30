"""De publieke code bakt geen bestaande bakkerij, beheeradres of contactpersoon in als default.

Een installatie zet tenant-specifieke waarden bewust via env/secrets. De settings worden
in een schone subprocess geladen: geen `.env`, alleen een SECRET_KEY plus de env die de
test meegeeft.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from core.language_assets import LANGUAGE_ASSET_PATHS
from core.middleware_csrf import VerifiedHostCsrfMiddleware

_NAMES = (
    "DIGEST_RATINGS_TENANT_SLUG",
    "WORKSHOP_EXTERNE_URL",
    "LANDING_NOTIFY_EMAIL",
    "RECIPE_RESET_PROTECTED_SLUGS",
    "DEMO_FROM_EMAIL",
    "PLATFORM_SUPPORT_EMAIL",
    "PLATFORM_SUPPORT_PHONE",
    "PLATFORM_SUPPORT_PHONE_DISPLAY",
    "PLATFORM_CONTACT_NAME",
    "PLATFORM_CONTACT_PHOTO_URL",
    "PLATFORM_FROM_NAME",
    "PLATFORM_FROM_EMAIL",
)


def _load_settings(
    extra_env: dict[str, str],
    names: tuple[str, ...] = _NAMES,
    module: str = "base",
) -> dict[str, object]:
    code = (
        "import json\n"
        "import environ\n"
        "environ.Env.read_env = classmethod(lambda cls, *a, **k: None)\n"
        f"import bakery_backoffice.settings.{module} as b\n"
        f"print(json.dumps({{n: getattr(b, n) for n in {names!r}}}, default=str))\n"
    )
    result = subprocess.run(  # noqa: S603 - vaste code, eigen interpreter
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=Path(settings.BASE_DIR),
        env={"PATH": os.environ["PATH"], "SECRET_KEY": "test-only", **extra_env},
    )
    loaded: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    return loaded


class TenantSettingsDefaultTests(SimpleTestCase):
    def test_defaults_zijn_leeg_zonder_env(self) -> None:
        self.assertEqual(
            _load_settings({}),
            {
                "DIGEST_RATINGS_TENANT_SLUG": "",
                "WORKSHOP_EXTERNE_URL": {},
                "LANDING_NOTIFY_EMAIL": "",
                "RECIPE_RESET_PROTECTED_SLUGS": [],
                "DEMO_FROM_EMAIL": "",
                "PLATFORM_SUPPORT_EMAIL": "",
                "PLATFORM_SUPPORT_PHONE": "",
                "PLATFORM_SUPPORT_PHONE_DISPLAY": "",
                "PLATFORM_CONTACT_NAME": "",
                "PLATFORM_CONTACT_PHOTO_URL": "",
                "PLATFORM_FROM_NAME": "",
                "PLATFORM_FROM_EMAIL": "",
            },
        )

    def test_env_vult_lijsten_en_per_slug_waarden(self) -> None:
        loaded = _load_settings(
            {
                "DIGEST_RATINGS_TENANT_SLUG": "bakker-a",
                "WORKSHOP_EXTERNE_URL": "bakker-a=https://bakker-a.example/workshop/?x=1",
                "LANDING_NOTIFY_EMAIL": "beheer@example.com",
                "RECIPE_RESET_PROTECTED_SLUGS": "bakker-a,bakker-b",
            }
        )
        self.assertEqual(loaded["DIGEST_RATINGS_TENANT_SLUG"], "bakker-a")
        self.assertEqual(
            loaded["WORKSHOP_EXTERNE_URL"],
            {"bakker-a": "https://bakker-a.example/workshop/?x=1"},
        )
        self.assertEqual(loaded["LANDING_NOTIFY_EMAIL"], "beheer@example.com")
        self.assertEqual(loaded["RECIPE_RESET_PROTECTED_SLUGS"], ["bakker-a", "bakker-b"])

    def test_platformdomein_uit_env_met_standaard(self) -> None:
        naam = ("MADEFLOW_DOMAIN",)
        self.assertEqual(_load_settings({}, naam)["MADEFLOW_DOMAIN"], "madeflow.nl")
        self.assertEqual(
            _load_settings({"MADEFLOW_DOMAIN": ""}, naam)["MADEFLOW_DOMAIN"], "madeflow.nl"
        )
        self.assertEqual(
            _load_settings({"MADEFLOW_DOMAIN": "bakkerij.example"}, naam)["MADEFLOW_DOMAIN"],
            "bakkerij.example",
        )

    def test_oauth_terugkeeradressen_volgen_het_platformdomein(self) -> None:
        namen = ("MOLLIE_OAUTH_REDIRECT_URI", "MONEYBIRD_REDIRECT_URI", "EXACT_REDIRECT_URI")
        standaard = _load_settings({}, namen)
        self.assertEqual(
            standaard["MOLLIE_OAUTH_REDIRECT_URI"], "https://madeflow.nl/oauth/callback/mollie/"
        )
        eigen = _load_settings({"MADEFLOW_DOMAIN": "bakkerij.example"}, namen)
        self.assertEqual(
            eigen,
            {
                "MOLLIE_OAUTH_REDIRECT_URI": "https://bakkerij.example/oauth/callback/mollie/",
                "MONEYBIRD_REDIRECT_URI": "https://bakkerij.example/oauth/callback/moneybird/",
                "EXACT_REDIRECT_URI": "https://bakkerij.example/oauth/callback/exact/",
            },
        )

    def test_lokale_mailopvang_alleen_met_smtp_host(self) -> None:
        namen = ("EMAIL_BACKEND", "EMAIL_HOST", "EMAIL_PORT")
        zonder = _load_settings({}, ("EMAIL_BACKEND",))
        self.assertEqual(zonder["EMAIL_BACKEND"], "django.core.mail.backends.console.EmailBackend")
        met = _load_settings({"EMAIL_SMTP_HOST": "mailpit"}, namen)
        self.assertEqual(
            met,
            {
                "EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
                "EMAIL_HOST": "mailpit",
                "EMAIL_PORT": 1025,
            },
        )


class PrivateAppsUitTests(SimpleTestCase):
    """Zonder private apps verwijzen settings nergens naar hun modules (anders start web niet)."""

    _PRIVE = ("landing", "onboarding", "platform_admin", "platform_mail", "linkedin", "demo_tour")

    def test_middleware_en_contextprocessors_zonder_private_apps(self) -> None:
        loaded = _load_settings({"MADEFLOW_PRIVATE_APPS": "false"}, ("MIDDLEWARE", "TEMPLATES"))
        paden = list(loaded["MIDDLEWARE"])  # type: ignore[call-overload]
        paden += loaded["TEMPLATES"][0]["OPTIONS"]["context_processors"]  # type: ignore[index]
        for pad in paden:
            self.assertNotIn(pad.split(".", 1)[0], self._PRIVE, pad)

    def test_een_bakkerij_per_installatie_zonder_beheerconsole(self) -> None:
        zonder = _load_settings({"MADEFLOW_PRIVATE_APPS": "false"}, ("MEERDERE_BAKKERIJEN",))
        self.assertIs(zonder["MEERDERE_BAKKERIJEN"], False)
        aan = _load_settings(
            {"MADEFLOW_PRIVATE_APPS": "false", "MEERDERE_BAKKERIJEN": "true"},
            ("MEERDERE_BAKKERIJEN",),
        )
        self.assertIs(aan["MEERDERE_BAKKERIJEN"], True)

    def test_meerdere_bakkerijen_met_beheerconsole(self) -> None:
        if not (Path(settings.BASE_DIR) / "platform_admin" / "apps.py").is_file():
            self.skipTest("private app platform_admin zit niet in deze checkout")
        self.assertIs(_load_settings({}, ("MEERDERE_BAKKERIJEN",))["MEERDERE_BAKKERIJEN"], True)

    def test_onboarding_middleware_vlak_voor_2fa_gate_met_private_apps(self) -> None:
        if not (Path(settings.BASE_DIR) / "onboarding" / "apps.py").is_file():
            self.skipTest("private app onboarding zit niet in deze checkout")
        middleware = list(_load_settings({}, ("MIDDLEWARE",))["MIDDLEWARE"])  # type: ignore[call-overload]
        plek = middleware.index("onboarding.middleware.OnboardingMiddleware")
        self.assertEqual(middleware[plek + 1], "accounts.middleware_totp.TotpEnforcementMiddleware")


class DeploySettingsDomeinTests(SimpleTestCase):
    """deploy.py gebruikt het eigen platformdomein, niet vast madeflow.nl."""

    _ENV = {
        "ALLOWED_HOSTS": "bakkerij.example",
        "DATABASE_URL": "postgres://u:p@db:5432/x",
        "FIELD_ENCRYPTION_KEY": "test-only",
        "POSTGRES_PASSWORD": "test-only-sterk",
    }
    _NAMEN = ("STATIC_ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS")

    def _lijsten(self, env: dict[str, str]) -> tuple[list[str], list[str]]:
        # deploy.py eist de gebouwde taalbestanden (meertaligheid); die staan alleen in de image.
        with tempfile.TemporaryDirectory() as taalmap:
            for pad in LANGUAGE_ASSET_PATHS.values():
                doel = Path(taalmap) / pad
                doel.parent.mkdir(parents=True, exist_ok=True)
                doel.write_text("// test\n", encoding="utf-8")
            loaded = _load_settings(
                {**env, "MADEFLOW_LANGUAGE_ASSET_DIR": taalmap}, self._NAMEN, module="deploy"
            )
        return list(loaded["STATIC_ALLOWED_HOSTS"]), list(loaded["CSRF_TRUSTED_ORIGINS"])  # type: ignore[call-overload]

    def test_standaard_blijft_madeflow(self) -> None:
        hosts, origins = self._lijsten(self._ENV)
        self.assertIn(".madeflow.nl", hosts)
        self.assertNotIn("https://*.madeflow.nl", origins)

    def test_eigen_domein_vervangt_madeflow(self) -> None:
        hosts, origins = self._lijsten({**self._ENV, "MADEFLOW_DOMAIN": "localhost"})
        self.assertIn(".localhost", hosts)
        self.assertNotIn(".madeflow.nl", hosts)
        self.assertNotIn("https://*.localhost", origins)

    def test_geen_wildcard_origin_voor_het_platformdomein(self) -> None:
        """ISO-6: de webshop van bakkerij A is geen vertrouwde origin voor bakkerij B."""
        _, origins = self._lijsten(self._ENV)
        self.assertEqual([o for o in origins if "*" in o], [])

        rf = RequestFactory()
        mw = VerifiedHostCsrfMiddleware(lambda r: HttpResponse())
        token = "A" * 32
        with override_settings(
            CSRF_TRUSTED_ORIGINS=origins,
            ALLOWED_HOSTS=["*"],
            STATIC_ALLOWED_HOSTS=["bakkerij.example", ".madeflow.nl"],
            # Django's eigen 403-view: de MadeFlow-variant rendert met tenant/user-context.
            CSRF_FAILURE_VIEW="django.views.csrf.csrf_failure",
        ):
            for origin, verwacht in (
                ("https://bakkera.madeflow.nl", 403),
                ("https://bakkerb-backoffice.madeflow.nl", None),
            ):
                request = rf.post(
                    "/settings/medewerkers/",
                    {"csrfmiddlewaretoken": token},
                    secure=True,
                    SERVER_NAME="bakkerb-backoffice.madeflow.nl",
                    HTTP_ORIGIN=origin,
                )
                request.COOKIES[settings.CSRF_COOKIE_NAME] = token
                mw.process_request(request)
                antwoord = mw.process_view(request, lambda r: HttpResponse(), (), {})
                with self.subTest(origin=origin):
                    self.assertEqual(antwoord and antwoord.status_code, verwacht)

    def test_zonder_eigenaarswachtwoord_start_de_app_rol_gewoon(self) -> None:
        """De entrypoints wissen POSTGRES_PASSWORD bij de app-rol (ADR-0019 Regel 7)."""
        env = {k: v for k, v in self._ENV.items() if k != "POSTGRES_PASSWORD"}
        hosts, _ = self._lijsten(env)
        self.assertIn(".madeflow.nl", hosts)
        hosts, _ = self._lijsten({**self._ENV, "POSTGRES_PASSWORD": ""})  # compose zet het leeg
        self.assertIn(".madeflow.nl", hosts)

    def test_zwak_eigenaarswachtwoord_blijft_geweigerd(self) -> None:
        with self.assertRaises(subprocess.CalledProcessError):
            self._lijsten({**self._ENV, "POSTGRES_PASSWORD": "postgres"})


class DevSettingsDatabaseTests(SimpleTestCase):
    """dev.py: standaard SQLite, met DATABASE_URL Postgres (losse demo, scripts/zelf/demo.sh)."""

    def test_zonder_database_url_sqlite(self) -> None:
        db = _load_settings({}, ("DATABASES",), module="dev")["DATABASES"]
        self.assertEqual(db["default"]["ENGINE"], "django.db.backends.sqlite3")  # type: ignore[index]

    def test_met_database_url_postgres(self) -> None:
        env = {"DATABASE_URL": "postgres://u:p@db:5432/demo"}
        db = _load_settings(env, ("DATABASES",), module="dev")["DATABASES"]
        self.assertEqual(db["default"]["NAME"], "demo")  # type: ignore[index]
        self.assertIn("postgresql", db["default"]["ENGINE"])  # type: ignore[index]
