"""Bevestigingsmail bij een eenmalig toegevoegd product (COMMIT_4)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import ANY, patch

from accounts.models import CustomerAccount
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.exceptions import MailgunPermanent
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.extra_lines import add_extra_line, remove_extra_line
from recurring_orders.tests_closure_skip import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

TODAY = date(2026, 5, 6)
RUN_DATE = TODAY + timedelta(days=2)
_ENQUEUE = "recurring_orders.services.extra_lines.enqueue"


class ExtraAddedMailTests(FrozenTimeMixin, MadeFlowTestCase):
    """Eén mail per klaargezette extra, met de feiten uit dezelfde bron als de kaart."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["name", "email"])
        self.brood = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.croissant = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.croissant, category=self.price_category, price=Decimal("2.00")
        )
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        template_order = _make_template_order(self.tenant, self.customer, self.brood, self.location)
        self.schedule = _make_schedule(
            self.tenant, self.customer, template_order, next_run=RUN_DATE
        )

    def _add(self, quantity: int = 2) -> ScheduleExtraLine:
        return add_extra_line(
            self.schedule,
            self.croissant,
            quantity,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )

    def test_toevoegen_zet_een_mail_klaar_met_idempotency_key_op_extra(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            extra = self._add()

        mock_enqueue.assert_called_once_with(
            tenant_id=self.tenant.id,
            mail_type="recurring_extra_added",
            recipient="marieke@example.com",
            context_ids={"extra_id": extra.pk},
            idempotency_key=f"recurring-extra:{self.schedule.pk}:{extra.pk}:{extra.quantity}",
            # Taalcontext van de vaste bestelling (COMMIT_78C002); NL-pad geeft None.
            communication_context=ANY,
        )

    def test_ophogen_geeft_een_nieuwe_bevestiging_met_het_juiste_aantal(self) -> None:
        """Zelfde regel, ander aantal: de klant hoort het nieuwe bedrag te lezen."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            eerste = self._add(1)
            tweede = self._add(1)

        self.assertEqual(eerste.pk, tweede.pk)
        keys = [call.kwargs["idempotency_key"] for call in mock_enqueue.call_args_list]
        self.assertEqual(
            keys,
            [
                f"recurring-extra:{self.schedule.pk}:{eerste.pk}:1",
                f"recurring-extra:{self.schedule.pk}:{eerste.pk}:2",
            ],
        )

    def test_elke_echte_wijziging_krijgt_een_eigen_bevestiging(self) -> None:
        """Twee keer klikken is twee keer meer brood, dus twee keer een eerlijk bedrag.

        De sleutel dedupliceert alleen een herhaalde verzending van DEZELFDE
        hoeveelheid (wachtrij-retry). Het echte dubbelklik-risico zit in de
        browser en wordt daar afgevangen door de knop te blokkeren tot de pagina
        herlaadt (`recurring_extra.js`, `extraBusy`).
        """
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            extra = self._add(1)
            self._add(1)

        keys = [call.kwargs["idempotency_key"] for call in mock_enqueue.call_args_list]
        self.assertEqual(
            keys,
            [
                f"recurring-extra:{self.schedule.pk}:{extra.pk}:1",
                f"recurring-extra:{self.schedule.pk}:{extra.pk}:2",
            ],
        )

    def test_verwijderen_stuurt_geen_mail(self) -> None:
        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add()
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            remove_extra_line(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)

        mock_enqueue.assert_not_called()

    def test_klant_zonder_email_geeft_geen_mail_en_geen_fout(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.schedule.refresh_from_db()

        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            self._add()

        mock_enqueue.assert_not_called()

    def test_mail_noemt_wat_verandert_en_wat_blijft(self) -> None:
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added
        from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY

        self.assertIs(MAIL_TYPE_REGISTRY["recurring_extra_added"], render_recurring_extra_added)
        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(2)

        subject, html, plain, _from = render_recurring_extra_added(
            self.tenant.id, {"extra_id": extra.pk}
        )

        self.assertEqual(subject, "Je vaste bestelling: één keer iets extra's")
        for tekst in (
            "Eenmalig toegevoegd",
            "2x Croissant",
            # 2x 2,00 excl wordt 4,36 incl btw: dezelfde rekensom als de kaart.
            "4,36",
            "vrijdag 8 mei 2026",
            "Elke vrijdag",
            "Bakkerij",
            "Bekijk je vaste bestelling",
            "Weghalen kan tot de bestelling gemaakt wordt, via je account.",
        ):
            self.assertIn(tekst, html)
        self.assertIn("vrijdag 8 mei 2026", plain)
        self.assertIn("2x Croissant", plain)

    def test_mail_toont_de_vaste_regels_die_blijven(self) -> None:
        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(1)
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added

        _subject, html, _plain, _from = render_recurring_extra_added(
            self.tenant.id, {"extra_id": extra.pk}
        )

        self.assertIn("Brood", html)
        self.assertIn("2x", html)

    def test_renderer_weigert_extra_van_andere_tenant(self) -> None:
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added

        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add()

        with self.assertRaises(MailgunPermanent):
            render_recurring_extra_added(self.tenant.id + 999, {"extra_id": extra.pk})

    def test_renderer_zonder_extra_id_weigert(self) -> None:
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added

        with self.assertRaises(MailgunPermanent):
            render_recurring_extra_added(self.tenant.id, {})

    def test_mail_zonder_live_prijs_belooft_geen_nulbedrag(self) -> None:
        from notifications.email_queue._renderers_recurring import render_recurring_extra_added

        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(1)
        ProductPrice.objects.filter(product=self.croissant).delete()

        _subject, html, _plain, _from = render_recurring_extra_added(
            self.tenant.id, {"extra_id": extra.pk}
        )

        self.assertIn("1x Croissant", html)
        self.assertNotIn("0,00 extra", html)
        self.assertNotIn("&euro; extra", html)


class AmountForLineTests(ExtraAddedMailTests):
    """`amount_for_line` rekent een losse regel langs hetzelfde pad als de kaart."""

    def test_bedrag_van_een_extra_is_het_regelbedrag_van_de_kaart(self) -> None:
        from recurring_orders.services.mandate_overview import (
            amount_for_line,
            build_schedule_overview,
        )

        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(2)

        # Zelfde product, zelfde aantal: 2x Croissant in de template zou hetzelfde kosten.
        overview = build_schedule_overview(self.schedule, self.customer)
        brood_regel = next(line for line in overview.lines if line.product_name == "Brood")
        self.assertEqual(amount_for_line(extra, self.customer), Decimal("4.36"))
        self.assertEqual(brood_regel.amount, Decimal("10.90"))

    def test_zonder_prijs_geeft_none_in_plaats_van_nul(self) -> None:
        from recurring_orders.services.mandate_overview import amount_for_line

        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(1)
        ProductPrice.objects.filter(product=self.croissant).delete()

        self.assertIsNone(amount_for_line(extra, self.customer))


class PrijscontextTests(ExtraAddedMailTests):
    """`prijscontext_voor` levert de klantgegevens die de prijs bepalen."""

    def test_context_draagt_categorie_korting_en_btw_tonen(self) -> None:
        from recurring_orders.services.mandate_overview import prijscontext_voor

        context = prijscontext_voor(self.customer)

        self.assertEqual(context.category, self.customer.price_category)
        self.assertEqual(context.incl_vat, bool(self.customer.price_category.display_incl_vat))
        self.assertIsNotNone(context.account)

    def test_hergebruikte_context_geeft_hetzelfde_bedrag(self) -> None:
        from recurring_orders.services.mandate_overview import amount_for_line, prijscontext_voor

        with patch(_ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            extra = self._add(2)
        context = prijscontext_voor(self.customer)

        self.assertEqual(
            amount_for_line(extra, self.customer, context=context),
            amount_for_line(extra, self.customer),
        )
