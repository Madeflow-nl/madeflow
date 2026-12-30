"""Cadeaucode, persoonlijke acties en mailboxbewijs blijven aparte bevoegdheden."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.services.newsletter_consent import confirm_newsletter
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import (
    CODE_ALPHABET,
    GIFT_TOKEN_MAX_AGE,
    InvalidGiftCredential,
    display_code,
    ensure_code,
    load_gift_token,
    lookup_code,
    mailbox_context_from_token,
    make_gift_token,
)
from products.models import Product


class GiftCredentialTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        clock = patch("django.core.signing.time.time", return_value=timezone.now().timestamp())
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="test",
            name="Cadeau",
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.grant = GiftGrant.objects.create(
            tenant=self.tenant,
            campaign=campaign,
            product=product,
            email="ontvanger@example.com",
            issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=90),
        )

    def test_same_right_keeps_code_and_expiry_and_is_encrypted_at_rest(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        self.assertEqual(ensure_code(self.tenant, self.grant.pk), code)
        expiry = self.grant.expires_at
        self.grant.refresh_from_db()
        self.assertEqual(self.grant.expires_at, expiry)
        self.assertEqual(self.grant.code, code)
        self.assertEqual(len(self.grant.code_digest), 64)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT code FROM gifts_giftgrant WHERE tenant_id=%s AND id=%s",
                [self.tenant.pk, self.grant.pk],
            )
            stored = cursor.fetchone()[0]
        self.assertTrue(stored.startswith("enc::"))
        self.assertNotIn(code, stored)

    def test_lookup_is_tenant_bound_and_accepts_manual_lowercase_entry(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        found = lookup_code(self.tenant, " " + code.lower() + " ")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.pk, self.grant.pk)
        self.assertIsNone(lookup_code(self.other_tenant, code))
        self.assertIsNone(lookup_code(self.tenant, "1234"))
        with self.assertRaises(InvalidGiftCredential):
            ensure_code(self.other_tenant, self.grant.pk)

    def test_code_alone_cannot_access_participation_or_confirm_consent(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        with self.assertRaises(InvalidGiftCredential):
            load_gift_token(self.tenant, code, purpose="confirm")
        with self.assertRaises(InvalidGiftCredential):
            mailbox_context_from_token(self.tenant, code)

    def test_token_checks_tenant_purpose_signature_and_missing_grant(self) -> None:
        token = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        self.assertEqual(load_gift_token(self.tenant, token, purpose="share").pk, self.grant.pk)
        for tenant, candidate, purpose in (
            (self.other_tenant, token, "share"),
            (self.tenant, token, "confirm"),
            (self.tenant, token + "tampered", "share"),
            (self.tenant, token, "unknown"),
        ):
            with self.subTest(purpose=purpose), self.assertRaises(InvalidGiftCredential) as exc:
                load_gift_token(tenant, candidate, purpose=purpose)
            self.assertNotIn(token, str(exc.exception))
        with self.assertRaises(InvalidGiftCredential):
            make_gift_token(self.tenant, self.grant.pk + 987654321, purpose="share")

    def test_token_has_maximum_age_independent_of_database_deadline(self) -> None:
        token = make_gift_token(self.tenant, self.grant.pk, purpose="confirm")
        self.clock.return_value += GIFT_TOKEN_MAX_AGE + 1
        with self.assertRaises(InvalidGiftCredential):
            load_gift_token(self.tenant, token, purpose="confirm")

    def test_code_and_mail_token_expire_at_exact_deadline(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        token = make_gift_token(self.tenant, self.grant.pk, purpose="confirm")
        with patch(
            "django.utils.timezone.now",
            return_value=self.grant.expires_at - timedelta(microseconds=1),
        ):
            self.assertIsNotNone(lookup_code(self.tenant, code))
            load_gift_token(self.tenant, token, purpose="confirm")
        for delta in (timedelta(0), timedelta(microseconds=1)):
            with patch("django.utils.timezone.now", return_value=self.grant.expires_at + delta):
                self.assertIsNone(lookup_code(self.tenant, code))
                with self.assertRaises(InvalidGiftCredential):
                    load_gift_token(self.tenant, token, purpose="confirm")
                with self.assertRaises(InvalidGiftCredential):
                    ensure_code(self.tenant, self.grant.pk)

    def test_verified_confirm_token_yields_real_internal_mailbox_proof(self) -> None:
        token = make_gift_token(self.tenant, self.grant.pk, purpose="confirm")
        context = mailbox_context_from_token(self.tenant, token)
        consent = confirm_newsletter(
            self.tenant, context, source="gift_optin", text_version="korenschoof-v1"
        )
        self.assertEqual(consent.email, self.grant.email)
        self.assertEqual(consent.status, "confirmed")
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with self.assertRaises(InvalidGiftCredential):
            mailbox_context_from_token(self.tenant, share)

    def test_issued_credentials_cannot_be_replaced_on_normal_save(self) -> None:
        ensure_code(self.tenant, self.grant.pk)
        self.grant.refresh_from_db()
        self.grant.code = "DIFFERENT"
        with self.assertRaises(ValidationError):
            self.grant.save()


class GiftCodeFormatTests(FrozenTimeMixin, TwoTenantTestCase):
    """Korte code: 8 tekens zonder 0/O/1/I/L, weergave met bestelvoorvoegsel."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.order_prefix = "KRS"
        self.tenant.save(update_fields=["order_prefix"])
        self.other_tenant.order_prefix = "BLU"
        self.other_tenant.save(update_fields=["order_prefix"])
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="test",
            name="Cadeau",
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.product = product
        self.grant = self._grant("ontvanger@example.com")

    def _grant(self, email: str) -> GiftGrant:
        return GiftGrant.objects.create(
            tenant=self.tenant,
            campaign=self.campaign,
            product=self.product,
            email=email,
            issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=90),
        )

    def test_new_code_is_eight_unambiguous_characters_shown_with_prefix(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        self.assertRegex(
            code, r"^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}$"
        )
        for char in "01OIL":
            self.assertNotIn(char, CODE_ALPHABET)
        self.assertEqual(display_code(self.tenant, code), f"KRS-{code}")

    def test_display_without_prefix_is_bare_code(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        self.tenant.order_prefix = ""
        self.assertEqual(display_code(self.tenant, code), code)

    def test_tolerant_entry_with_own_prefix_case_spaces_and_dashes(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        bare = code.replace("-", "")
        for entry in (
            f"KRS-{code}",
            f"krs {bare.lower()}",
            f" {bare[:2]} {bare[2:5]}-{bare[5:]} ",
            f"KRS{bare}",
            bare.lower(),
        ):
            with self.subTest(entry=entry):
                found = lookup_code(self.tenant, entry)
                self.assertIsNotNone(found)
                assert found is not None
                self.assertEqual(found.pk, self.grant.pk)

    def test_foreign_prefix_wrong_length_and_ambiguous_characters_fail_closed(self) -> None:
        code = ensure_code(self.tenant, self.grant.pk)
        bare = code.replace("-", "")
        for entry in (
            f"BLU-{code}",
            bare[:7],
            bare + "2",
            "O" + bare[1:],
            "1" + bare[1:],
            "",
            "KRS",
        ):
            with self.subTest(entry=entry):
                self.assertIsNone(lookup_code(self.tenant, entry))
        with self.assertRaises(InvalidGiftCredential):
            display_code(self.tenant, "ABC")

    def test_collision_draws_a_new_code(self) -> None:
        taken = ensure_code(self.tenant, self.grant.pk)
        second = self._grant("tweede@example.com")
        with patch(
            "gifts.services.credentials._new_code", side_effect=[taken, "2345-6789"]
        ) as draw:
            code = ensure_code(self.tenant, second.pk)
        self.assertEqual(code, "2345-6789")
        self.assertEqual(draw.call_count, 2)

    def test_collision_retries_are_bounded_then_fail_closed(self) -> None:
        taken = ensure_code(self.tenant, self.grant.pk)
        second = self._grant("tweede@example.com")
        with (
            patch("gifts.services.credentials._new_code", return_value=taken) as draw,
            self.assertRaises(InvalidGiftCredential),
        ):
            ensure_code(self.tenant, second.pk)
        self.assertEqual(draw.call_count, 5)
        second.refresh_from_db()
        self.assertEqual((second.code, second.code_digest), ("", ""))
