"""De kern werkt zonder de private MadeFlow-apps.

`platform_mail`, `platform_admin` en `onboarding` blijven privé (D5b). Elk kernpad dat die
apps optioneel gebruikt, moet zonder de app veilig terugvallen. De test simuleert een
ontbrekende app via ``apps.is_installed`` en blokkeert de import van de app-module: een
import zou dan een ImportError geven.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from core.models import Tenant
from core.test_base import MadeFlowTestCase, vereist_app
from notifications.models import EmailDeliveryLog
from notifications.tests.test_mailgun_webhook import SIGNING_KEY, WEBHOOK_URL, _make_payload
from notifications.webhook_tracking import _apply_platform_delivery
from orders.management.commands.verify_integrity import Command as VerifyIntegrity
from orders.views.accounting_oauth import _accounting_return_url
from payments.views_mollie_oauth import _callback_return_url

_ECHT_IS_INSTALLED: Callable[[str], bool] = apps.is_installed


def _zonder(*namen: str) -> ExitStack:
    """Context waarin de genoemde apps ontbreken en hun modules niet te importeren zijn."""
    stack = ExitStack()
    stack.enter_context(
        patch.object(
            apps, "is_installed", side_effect=lambda n: n not in namen and _ECHT_IS_INSTALLED(n)
        )
    )
    geblokkeerd = {f"{naam}.{sub}": None for naam in namen for sub in ("services", "models")}
    stack.enter_context(patch.dict(sys.modules, geblokkeerd))
    return stack


class PlatformMailOptioneelTests(MadeFlowTestCase):
    def test_tracking_zonder_platform_mail_doet_niets(self) -> None:
        with _zonder("platform_mail"):
            _apply_platform_delivery("1", EmailDeliveryLog.EventType.DELIVERED)

    @override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
    def test_mailgun_webhook_zonder_platform_mail_geeft_200(self) -> None:
        payload = _make_payload(event="delivered", event_id="zonder-pm")
        payload["event-data"]["user-variables"] = {"platform_message_id": "1"}
        with _zonder("platform_mail"):
            resp = Client().post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(EmailDeliveryLog.objects.exists())


class PlatformAdminOptioneelTests(MadeFlowTestCase):
    def test_integriteitstrend_zonder_platform_admin_slaat_over(self) -> None:
        with _zonder("platform_admin"):
            VerifyIntegrity._save_trend([], Tenant.objects.none())


class OnboardingOptioneelTests(MadeFlowTestCase):
    def test_oauth_terugkeer_zonder_wizard_gaat_naar_instellingen(self) -> None:
        with _zonder("onboarding"):
            mollie = _callback_return_url(self.tenant, "onboarding", "ok")
            boekhouding = _accounting_return_url(self.tenant, "onboarding", "moneybird", "ok")
        self.assertIn("koppeling=mollie&status=ok", mollie)
        self.assertIn("koppeling=moneybird&status=ok", boekhouding)
        self.assertNotIn("/onboarding/", mollie + boekhouding)


class ReceptenImportLayoutTests(MadeFlowTestCase):
    """De AI-receptimport woont in recipes en heeft platform_admin niet nodig."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])

    def test_zonder_platform_admin_neutrale_beheerlayout(self) -> None:
        with _zonder("platform_admin"):
            resp = self.client.get(reverse("recipes:recipe_import_start"))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "beheer/base.html")
        self.assertTemplateNotUsed(resp, "platform_admin/base.html")

    @vereist_app("platform_admin")
    def test_met_platform_admin_beheerconsole(self) -> None:
        resp = self.client.get(reverse("recipes:recipe_import_start"))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "platform_admin/base.html")


class OpenModusTests(SimpleTestCase):
    """Met MADEFLOW_PRIVATE_APPS=false start de kern zonder de vijf private apps."""

    def test_kern_start_en_routeert_zonder_private_apps(self) -> None:
        code = (
            "import django\n"
            "django.setup()\n"
            "from django.conf import settings\n"
            "from django.core.management import call_command\n"
            "from django.urls import Resolver404, resolve\n"
            "call_command('check')\n"
            "assert settings.PRIVATE_APPS == [], settings.PRIVATE_APPS\n"
            "for mod, pad in (('bakery_backoffice.urls_landing', '/notifications/webhooks/mailgun/'),"
            " ('bakery_backoffice.urls_landing', '/oauth/callback/mollie/'),"
            " ('bakery_backoffice.urls', '/recipes/import/')):\n"
            "    resolve(pad, urlconf=mod)\n"
            "for mod, pad in (('bakery_backoffice.urls', '/platform/'),"
            " ('bakery_backoffice.urls', '/onboarding/'),"
            " ('bakery_backoffice.urls_landing', '/voorwaarden/')):\n"
            "    try:\n"
            "        resolve(pad, urlconf=mod)\n"
            "    except Resolver404:\n"
            "        continue\n"
            "    raise AssertionError(pad)\n"
            "assert resolve('/demo-tour/', urlconf='shop.urls').url_name != 'shop-demo-tour'\n"
            "print('open-ok')\n"
        )
        env = {**os.environ, "MADEFLOW_PRIVATE_APPS": "false"}
        result = subprocess.run(  # noqa: S603 - vaste code, eigen interpreter
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=Path(settings.BASE_DIR),
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("open-ok", result.stdout)
