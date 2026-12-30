"""SECRET_KEY vervangen: afmeld- en cadeaulinks uit oude mails werken, de rest niet (punt 11)."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user
from django.contrib.auth.tokens import default_token_generator
from django.contrib.sessions.backends.db import SessionStore
from django.core import signing
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from accounts.views.tokens import make_magic_login_token, make_shop_auto_login_token
from core.services.legacy_signing import loads_met_oude_sleutels
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_links import (
    InvalidNewsletterLink,
    load_unsubscribe_email,
    load_unsubscribe_token,
    make_mailbox_unsubscribe_url,
    make_unsubscribe_url,
)
from gifts.models import GiftCampaign
from gifts.services.credentials import InvalidGiftCredential, load_gift_token, make_gift_token
from gifts.services.issuance import issue_signup_gift
from products.models import Product

OUD = "oude-sleutel-die-gelekt-is"
NIEUW = "nieuwe-sleutel-na-de-wissel"


def _laatste(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def _oud_token() -> str:
    with override_settings(SECRET_KEY=OUD):
        return signing.dumps({"a": 1}, salt="zout")


class LoadsMetOudeSleutelsTests(SimpleTestCase):
    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD])
    def test_oude_sleutel_werkt_als_die_is_opgegeven(self) -> None:
        self.assertEqual(loads_met_oude_sleutels(_oud_token(), salt="zout"), {"a": 1})

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[])
    def test_zonder_opgegeven_oude_sleutel_is_het_token_ongeldig(self) -> None:
        with self.assertRaises(signing.BadSignature):
            loads_met_oude_sleutels(_oud_token(), salt="zout")

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD])
    def test_andere_sleutel_andere_salt_en_verlopen_blijven_ongeldig(self) -> None:
        with override_settings(SECRET_KEY="iets-heel-anders"):
            vreemd = signing.dumps({"a": 1}, salt="zout")
        with self.assertRaises(signing.BadSignature):
            loads_met_oude_sleutels(vreemd, salt="zout")
        with self.assertRaises(signing.BadSignature):
            loads_met_oude_sleutels(_oud_token(), salt="ander-zout")
        with self.assertRaises(signing.SignatureExpired):
            loads_met_oude_sleutels(_oud_token(), salt="zout", max_age=-1)

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD])
    def test_nieuwe_tokens_gebruiken_de_nieuwe_sleutel(self) -> None:
        token = signing.dumps({"a": 2}, salt="zout")
        self.assertEqual(loads_met_oude_sleutels(token, salt="zout"), {"a": 2})
        with override_settings(SECRET_KEY=OUD):
            with self.assertRaises(signing.BadSignature):
                signing.loads(token, salt="zout")


class AfmeldlinksNaWisselTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="lezer@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        with override_settings(SECRET_KEY=OUD):
            self.oude_afmeldlink = _laatste(make_unsubscribe_url(self.tenant, self.consent.pk))
            self.oude_postbuslink = _laatste(
                make_mailbox_unsubscribe_url(self.tenant, "lezer@example.com")
            )

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD])
    def test_oude_afmeldlinks_werken_na_de_wissel(self) -> None:
        self.assertEqual(load_unsubscribe_token(self.tenant, self.oude_afmeldlink), self.consent)
        self.assertEqual(
            load_unsubscribe_email(self.tenant, self.oude_postbuslink), "lezer@example.com"
        )

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[])
    def test_zonder_oude_sleutel_werken_ze_niet(self) -> None:
        with self.assertRaises(InvalidNewsletterLink):
            load_unsubscribe_token(self.tenant, self.oude_afmeldlink)

    @override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD])
    def test_oude_afmeldlink_blijft_aan_zijn_eigen_tenant_gebonden(self) -> None:
        with self.assertRaises(InvalidNewsletterLink):
            load_unsubscribe_token(self.other_tenant, self.oude_afmeldlink)


class CadeaulinkNaWisselTests(TwoTenantTestCase):
    def test_oude_cadeaulink_werkt_na_de_wissel_en_zonder_oude_sleutel_niet(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            name="Gift",
            slug="gift",
            is_active=True,
            issuance_limit=5,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=1),
        )
        grant, _ = issue_signup_gift(self.tenant, campaign.pk, "vriend@example.com")
        with override_settings(SECRET_KEY=OUD):
            token = make_gift_token(self.tenant, grant.pk, purpose="checkout")
        with override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD]):
            self.assertEqual(load_gift_token(self.tenant, token, purpose="checkout"), grant)
            with self.assertRaises(InvalidGiftCredential):
                load_gift_token(self.tenant, token, purpose="share")  # ander doel
        with override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[]):
            with self.assertRaises(InvalidGiftCredential):
                load_gift_token(self.tenant, token, purpose="checkout")


class AccountLinksBlijvenOngeldigTests(MadeFlowTestCase):
    """Oude inloglinks, wachtwoordlinks en sessies werken na de wissel niet meer."""

    def test_oude_inloglinks_werken_niet_ook_niet_met_oude_sleutel_opgegeven(self) -> None:
        with override_settings(SECRET_KEY=OUD):
            magic = make_magic_login_token(self.user.pk)
            shop = make_shop_auto_login_token(self.user.pk)
            wachtwoord = default_token_generator.make_token(self.user)
        with override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD]):
            with self.assertRaises(signing.BadSignature):
                signing.loads(magic, max_age=900)
            with self.assertRaises(signing.BadSignature):
                signing.loads(shop, max_age=900)
            self.assertFalse(default_token_generator.check_token(self.user, wachtwoord))
            self.assertTrue(
                default_token_generator.check_token(
                    self.user, default_token_generator.make_token(self.user)
                )
            )

    def test_oude_sessie_is_na_de_wissel_uitgelogd(self) -> None:
        with override_settings(SECRET_KEY=OUD, LEGACY_SIGNING_KEYS=[]):
            self.client.force_login(self.user)
            sessiesleutel = self.client.session.session_key
            request = RequestFactory().get("/")
            request.session = SessionStore(sessiesleutel)
            self.assertEqual(get_user(request).pk, self.user.pk)
        with override_settings(SECRET_KEY=NIEUW, LEGACY_SIGNING_KEYS=[OUD]):
            request = RequestFactory().get("/")
            request.session = SessionStore(sessiesleutel)
            self.assertTrue(get_user(request).is_anonymous)
