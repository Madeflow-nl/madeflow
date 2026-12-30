"""Slot per taak in Redis: een taak loopt nooit dubbel, ook niet via cron én Beat tegelijk."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import cast
from unittest.mock import patch

import fakeredis
import redis
from celery.exceptions import SoftTimeLimitExceeded
from django.test import SimpleTestCase

from core import planning
from core.management.commands.run_cron import Command as RunCronCommand
from core.request_id import _request_id_var, _tenant_var
from core.services import planning as svc


class SlotTest(SimpleTestCase):
    def setUp(self) -> None:
        self.redis = fakeredis.FakeRedis()
        patcher = patch("core.services.planning._redis", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_tweede_houder_krijgt_het_slot_niet(self) -> None:
        with svc.slot("generate_invoices", 100) as eerste:
            self.assertTrue(eerste)
            with svc.slot("generate_invoices", 100) as tweede:
                self.assertFalse(tweede)

    def test_slot_vrij_na_afloop_ook_bij_een_fout(self) -> None:
        with self.assertRaises(RuntimeError), svc.slot("t", 100):
            raise RuntimeError("taak faalt")
        with svc.slot("t", 100) as weer:
            self.assertTrue(weer)

    def test_ttl_gezet_zodat_een_dode_houder_het_slot_niet_eeuwig_houdt(self) -> None:
        with svc.slot("t", 1860):
            self.assertEqual(self.redis.ttl(f"{svc.SLOT_PREFIX}t"), 1860)

    def test_geeft_een_overgenomen_slot_niet_vrij(self) -> None:
        sleutel = f"{svc.SLOT_PREFIX}t"
        with svc.slot("t", 100):
            self.redis.set(sleutel, "van-een-ander")
        self.assertEqual(self.redis.get(sleutel), b"van-een-ander")

    def test_andere_taak_heeft_een_eigen_slot(self) -> None:
        with svc.slot("a", 100) as a, svc.slot("b", 100) as b:
            self.assertTrue(a and b)

    def test_redis_weg_dan_loopt_de_taak_door(self) -> None:
        kapot = patch.object(self.redis, "set", side_effect=redis.ConnectionError("weg"))
        with kapot, svc.slot("t", 100) as genomen:
            self.assertTrue(genomen)


class SlotZonderRedisTest(SimpleTestCase):
    def test_zonder_broker_url_geen_slot_en_wel_door(self) -> None:
        with self.settings(CELERY_BROKER_URL=""), svc.slot("t", 100) as genomen:
            self.assertTrue(genomen)


class SlotnaamEnLimietTest(SimpleTestCase):
    def test_slotnaam_gelijk_aan_de_takenlijst(self) -> None:
        for taak in planning.TAKEN:
            with self.subTest(taak=taak.naam):
                self.assertEqual(svc.slotnaam((taak.command, *taak.args)), taak.slot)

    def test_limiet_zoals_de_wrapper(self) -> None:
        self.assertEqual(svc.limiet_voor(["run_code_audit"]), 7200)
        self.assertEqual(svc.limiet_voor(["generate_invoices"]), 1800)
        self.assertEqual(svc.limiet_voor(["onbekend"]), 1800)


class RunCronNeemtHetSlotTest(SimpleTestCase):
    def setUp(self) -> None:
        self.redis = fakeredis.FakeRedis()
        patcher = patch("core.services.planning._redis", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_bezet_slot_slaat_de_cron_run_over(self) -> None:
        argv = ["manage.py", "run_cron", "check_backup_freshness", "--max-age-hours", "2"]
        with (
            svc.slot("check_backup_freshness_--max-age-hours_2", 100),
            patch("core.management.commands.run_cron.execute_from_command_line") as uitvoer,
        ):
            cmd = RunCronCommand()
            with patch.object(cmd.stdout, "write") as schrijf:
                cmd.run_from_argv(argv)
        uitvoer.assert_not_called()
        self.assertIn("CRON_OVERGESLAGEN", schrijf.call_args.args[0])

    def test_vrij_slot_draait_en_geeft_daarna_vrij(self) -> None:
        argv = ["manage.py", "run_cron", "generate_invoices"]
        with patch("core.management.commands.run_cron.execute_from_command_line") as uitvoer:
            RunCronCommand().run_from_argv(argv)
        uitvoer.assert_called_once_with(["manage.py", "generate_invoices"])
        self.assertIsNone(self.redis.get(f"{svc.SLOT_PREFIX}generate_invoices"))


class VoerPlanningstaakUitTest(SimpleTestCase):
    """De Beat-route: één taak uit de lijst, slot, eigen context, melden bij afbreken."""

    def setUp(self) -> None:
        self.redis = fakeredis.FakeRedis()
        for doel, waarde in (
            ("core.services.planning._redis", self.redis),
            ("core.services.planning.close_old_connections", None),
        ):
            patcher = patch(doel, return_value=waarde)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_onbekende_naam_draait_niets(self) -> None:
        with patch("core.services.planning.call_command") as cmd, self.assertRaises(KeyError):
            svc.voer_planningstaak_uit("flush")
        cmd.assert_not_called()

    def test_draait_het_command_met_zijn_argumenten(self) -> None:
        with patch("core.services.planning.call_command") as cmd:
            uitkomst = svc.voer_planningstaak_uit("cleanup_old_activity_logs")
        self.assertEqual(uitkomst, "klaar")
        self.assertEqual(cmd.call_args.args, ("cleanup_old_activity_logs", "--apply"))

    def test_bezet_slot_slaat_over(self) -> None:
        with (
            svc.slot("generate_invoices", 100),
            patch("core.services.planning.call_command") as cmd,
        ):
            self.assertEqual(svc.voer_planningstaak_uit("generate_invoices"), "overgeslagen")
        cmd.assert_not_called()

    def test_tenant_en_correlation_id_lekken_niet_naar_de_volgende_taak(self) -> None:
        gezien: list[str] = []

        def zet_tenant(*args: object, **kwargs: object) -> None:
            gezien.append(_request_id_var.get())
            _tenant_var.set("bakkerij-a")

        with patch("core.services.planning.call_command", side_effect=zet_tenant):
            svc.voer_planningstaak_uit("cancel_expired_orders")
            svc.voer_planningstaak_uit("opschonen_held_carts")
        self.assertEqual(_tenant_var.get(), "unknown")
        self.assertEqual(_request_id_var.get(), "-")
        self.assertEqual(len(set(gezien)), 2)
        self.assertTrue(all(g.startswith("cron-") for g in gezien))

    def test_fout_wordt_gemeld_opnieuw_opgegooid_en_slot_vrij(self) -> None:
        with (
            patch("core.services.planning.call_command", side_effect=ValueError("stuk")),
            patch("core.services.planning.meld_afgebroken") as meld,
            self.assertRaises(ValueError),
        ):
            svc.voer_planningstaak_uit("generate_invoices")
        meld.assert_called_once_with(["generate_invoices"], "fout: ValueError")
        self.assertIsNone(self.redis.get(f"{svc.SLOT_PREFIX}generate_invoices"))

    def test_tijdslimiet_wordt_als_tijdslimiet_gemeld(self) -> None:
        with (
            patch("core.services.planning.call_command", side_effect=SoftTimeLimitExceeded()),
            patch("core.services.planning.meld_afgebroken") as meld,
            self.assertRaises(SoftTimeLimitExceeded),
        ):
            svc.voer_planningstaak_uit("send_order_reminders")
        meld.assert_called_once_with(["send_order_reminders"], "tijdslimiet")

    def test_uitvoer_van_het_command_gaat_mee_in_de_log(self) -> None:
        def schrijf(*args: object, stdout: StringIO, **kwargs: object) -> None:
            stdout.write("BTCPay-reconciliatie: 0 verwerkt")

        with (
            patch("core.services.planning.call_command", side_effect=schrijf),
            patch("core.services.planning.logger") as log,
        ):
            svc.voer_planningstaak_uit("reconcile_btcpay_invoices")
        uitvoer = [c for c in log.info.call_args_list if c.args[0] == "planning_uitvoer"]
        self.assertIn("0 verwerkt", uitvoer[0].kwargs["uitvoer"])


class MeldAfgebrokenTest(SimpleTestCase):
    def test_beat_route_meldt_zonder_rc(self) -> None:
        with (
            patch("core.services.planning.sentry_sdk") as sentry,
            patch("orders.services.factuurrun_bewaking.stuur_platformmail") as mail,
        ):
            gevonden = svc.meld_afgebroken(["send_order_reminders"], "fout: ValueError")
        self.assertEqual(gevonden, 0)
        self.assertNotIn("rc=", sentry.capture_message.call_args.args[0])
        self.assertIn("stopte voortijdig", mail.call_args.args[1][0])

    def test_mail_die_faalt_laat_de_melding_niet_crashen(self) -> None:
        with (
            patch("core.services.planning.sentry_sdk"),
            patch(
                "orders.services.factuurrun_bewaking.stuur_platformmail",
                side_effect=RuntimeError("smtp"),
            ),
        ):
            self.assertEqual(svc.meld_afgebroken(["x"], "tijdslimiet", rc=124), 0)


class PlanningstaakTaskTest(SimpleTestCase):
    def test_taak_is_dun_en_geregistreerd(self) -> None:
        from core.tasks import planningstaak

        self.assertEqual(planningstaak.name, "core.tasks.planningstaak")
        with patch("core.tasks.voer_planningstaak_uit", return_value="klaar") as uit:
            self.assertEqual(planningstaak("generate_invoices"), "klaar")
        uit.assert_called_once_with("generate_invoices", herhaald=False)


class GedodePlanningstaakTest(SimpleTestCase):
    """Een gedood workerkind (OOM) of harde tijdslimiet: nooit stil, nooit automatisch opnieuw."""

    def test_gedood_kind_wordt_gemeld_met_het_echte_command(self) -> None:
        from billiard.exceptions import WorkerLostError

        from core.tasks import meld_gedode_planningstaak

        with patch("core.tasks.meld_afgebroken") as meld:
            gemeld = meld_gedode_planningstaak(
                WorkerLostError("signal 9"), ["cleanup_old_activity_logs"]
            )
        self.assertTrue(gemeld)
        meld.assert_called_once()
        self.assertEqual(meld.call_args.args[0], ["cleanup_old_activity_logs", "--apply"])
        self.assertIn("geheugen", meld.call_args.args[1])

    def test_harde_tijdslimiet_wordt_gemeld(self) -> None:
        from celery.exceptions import TimeLimitExceeded

        from core.tasks import meld_gedode_planningstaak

        with patch("core.tasks.meld_afgebroken") as meld:
            self.assertTrue(
                meld_gedode_planningstaak(TimeLimitExceeded(1860), ["generate_invoices"])
            )
        self.assertEqual(meld.call_args.args, (["generate_invoices"], "harde tijdslimiet"))

    def test_slot_van_het_gedode_kind_wordt_opgeruimd(self) -> None:
        from billiard.exceptions import WorkerLostError

        from core.tasks import meld_gedode_planningstaak

        r = fakeredis.FakeRedis()
        taak = planning.taak("cleanup_old_activity_logs")
        r.set(f"{svc.SLOT_PREFIX}{taak.slot}", "token-van-het-dode-kind", ex=1860)
        r.set(f"{svc.SLOT_PREFIX}ander", "blijft", ex=100)
        with (
            patch("core.services.planning._redis", return_value=r),
            patch("core.tasks.meld_afgebroken"),
        ):
            meld_gedode_planningstaak(WorkerLostError("signal 9"), ["cleanup_old_activity_logs"])
        self.assertIsNone(r.get(f"{svc.SLOT_PREFIX}{taak.slot}"))
        self.assertEqual(r.get(f"{svc.SLOT_PREFIX}ander"), b"blijft")
        with (
            patch("core.services.planning._redis", return_value=r),
            svc.slot(taak.slot, 100) as genomen,
        ):
            self.assertTrue(genomen)

    def test_slot_opruimen_zonder_redis_meldt_toch(self) -> None:
        from billiard.exceptions import WorkerLostError

        from core.tasks import meld_gedode_planningstaak

        r = fakeredis.FakeRedis()
        kapot = patch.object(r, "delete", side_effect=redis.ConnectionError("weg"))
        with (
            patch("core.services.planning._redis", return_value=r),
            kapot,
            patch("core.tasks.meld_afgebroken") as meld,
        ):
            self.assertTrue(
                meld_gedode_planningstaak(WorkerLostError("signal 9"), ["generate_invoices"])
            )
        meld.assert_called_once()

    def test_onbekende_taak_raakt_geen_slot(self) -> None:
        from billiard.exceptions import WorkerLostError

        from core.tasks import meld_gedode_planningstaak

        with patch("core.tasks.ruim_slot_op") as ruim, patch("core.tasks.meld_afgebroken"):
            meld_gedode_planningstaak(WorkerLostError("signal 9"), ["bestaat_niet"])
        ruim.assert_not_called()

    def test_gewone_fout_meldt_de_taak_al_zelf(self) -> None:
        from core.tasks import meld_gedode_planningstaak

        with patch("core.tasks.meld_afgebroken") as meld:
            self.assertFalse(meld_gedode_planningstaak(ValueError("x"), ["generate_invoices"]))
        meld.assert_not_called()

    def test_geen_automatische_herhaling_na_worker_verlies(self) -> None:
        from core.tasks import planningstaak

        self.assertTrue(planningstaak.acks_late)
        self.assertFalse(planningstaak.reject_on_worker_lost)


class BrokerInstellingenTest(SimpleTestCase):
    def test_visibility_ruim_boven_de_langste_planningstaak(self) -> None:
        from pathlib import Path

        tekst = (
            Path(__file__).resolve().parent.parent / "bakery_backoffice/settings/deploy.py"
        ).read_text()
        m = re.search(r'"visibility_timeout": (\d+)', tekst)
        assert m is not None
        langste = max(t.limiet for t in planning.TAKEN) + svc.SLOT_MARGE
        self.assertGreater(int(m.group(1)), langste + 600)

    def test_workerlog_volgt_de_django_logging(self) -> None:
        from pathlib import Path

        tekst = (
            Path(__file__).resolve().parent.parent / "bakery_backoffice/settings/deploy.py"
        ).read_text()
        self.assertIn("CELERY_WORKER_HIJACK_ROOT_LOGGER = False", tekst)

    def test_beat_plant_in_utc_net_als_cron(self) -> None:
        from django.conf import settings

        from bakery_backoffice.celery import app

        self.assertEqual(settings.CELERY_TIMEZONE, "UTC")
        self.assertEqual(str(app.timezone), "UTC")


class BeatSchemaTest(SimpleTestCase):
    def test_elk_profiel_geeft_precies_zijn_taken(self) -> None:
        for profiel in planning.PROFIELEN:
            with self.subTest(profiel=profiel):
                schema = planning.beat_schema(profiel)
                self.assertEqual(set(schema), {t.naam for t in planning.taken_voor(profiel)})

    def test_geldtaak_op_de_geldqueue_met_tijdslimieten(self) -> None:
        entry = planning.beat_schema(planning.HLW)["generate_invoices"]
        self.assertEqual(entry["task"], "core.tasks.planningstaak")
        self.assertEqual(entry["args"], ("generate_invoices",))
        self.assertEqual(
            entry["options"],
            {"queue": "planning-geld", "soft_time_limit": 1800, "time_limit": 1860},
        )
        self.assertEqual(
            planning.beat_schema(planning.HLW)["cancel_expired_orders"]["options"]["queue"],
            "planning",
        )

    def test_schema_gelijk_aan_de_crontab_regel(self) -> None:
        from celery.schedules import crontab

        s = planning.beat_schema(planning.HLW)["send_order_reminders"]["schedule"]
        assert isinstance(s, crontab)
        self.assertEqual(sorted(s.minute), [1, 16, 31, 46])
        vakantie = planning.beat_schema(planning.HLW)["check_schoolvakantie_data"]["schedule"]
        assert isinstance(vakantie, crontab)
        self.assertEqual(vakantie.month_of_year, {5})

    def test_backupcontrole_nooit_via_beat_en_demo_wel_demodata(self) -> None:
        for profiel in planning.PROFIELEN:
            namen = " ".join(planning.beat_schema(profiel))
            self.assertNotIn("check_backup_freshness", namen)
        self.assertIn("refresh_demo_orders", planning.beat_schema(planning.DEMO))

    def test_settings_laden_het_hlw_schema_als_standaard(self) -> None:
        from django.conf import settings

        self.assertEqual(settings.PLANNING_PROFIEL, "hlw")
        self.assertIn("send_mail_digest", settings.CELERY_BEAT_SCHEDULE)


class InhalenTest(SimpleTestCase):
    """Met de echte klok: ``timezone.now()`` (UTC), zoals de worker hem meegeeft."""

    def _nl(self, uur: int, minuut: int) -> datetime:
        # Naam historisch; dit is UTC, zoals cron en Beat plannen.
        return datetime(2026, 12, 28, uur, minuut, tzinfo=UTC)

    def test_bakdagherinnering_op_tijd_loopt(self) -> None:
        taak = planning.taak("send_baking_reminders")
        self.assertFalse(svc.te_laat(taak, self._nl(18, 0)))
        self.assertFalse(svc.te_laat(taak, self._nl(18, 20)))

    def test_bakdagherinnering_uren_later_slaat_over(self) -> None:
        taak = planning.taak("send_baking_reminders")
        self.assertTrue(svc.te_laat(taak, self._nl(20, 30)))
        with (
            patch("core.services.planning.timezone.now", return_value=self._nl(20, 30)),
            patch("core.services.planning.call_command") as cmd,
        ):
            self.assertEqual(svc.voer_planningstaak_uit("send_baking_reminders"), "te laat")
        cmd.assert_not_called()

    def test_inhaalbare_taak_loopt_altijd(self) -> None:
        with (
            patch("core.services.planning.timezone.now", return_value=self._nl(20, 30)),
            patch("core.services.planning._redis", return_value=None),
            patch("core.services.planning.close_old_connections"),
            patch("core.services.planning.call_command") as cmd,
        ):
            self.assertEqual(svc.voer_planningstaak_uit("cancel_expired_orders"), "klaar")
        cmd.assert_called_once()


class PlanningControleTest(SimpleTestCase):
    """Een geplande run die ruim voorbij is zonder geslaagde run, valt op."""

    def setUp(self) -> None:
        self.tz = UTC
        self.redis = fakeredis.FakeRedis()
        patcher = patch("core.services.planning._redis", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _tijd(self, dag: int, uur: int, minuut: int = 0) -> datetime:
        return datetime(2026, 12, dag, uur, minuut, tzinfo=self.tz)

    def _gelopen(self, naam: str, wanneer: datetime) -> None:
        with patch("core.services.planning.timezone.now", return_value=wanneer):
            svc.noteer_gelopen(planning.taak(naam), 1.0)

    def test_net_gestart_is_niets_achter(self) -> None:
        self.assertEqual(svc.achterstallig(planning.HLW, self._tijd(28, 12)), [])

    def test_factuurrun_die_vandaag_niet_liep_is_achter(self) -> None:
        self.redis.set(svc.SINDS_SLEUTEL, str(self._tijd(27, 12).timestamp()))
        for t in planning.taken_voor(planning.HLW):
            if t.naam != "generate_invoices":
                self._gelopen(t.naam, self._tijd(28, 6, 59))
        self._gelopen("generate_invoices", self._tijd(27, 6, 6))
        # 06:05 + 30 min limiet + 15 min speling: om 06:40 nog niets, om 07:00 wel.
        self.assertNotIn(
            "generate_invoices", svc.achterstallig(planning.HLW, self._tijd(28, 6, 40))
        )
        self.assertIn("generate_invoices", svc.achterstallig(planning.HLW, self._tijd(28, 7, 0)))

    def test_gelopen_taak_is_niet_achter(self) -> None:
        self.redis.set(svc.SINDS_SLEUTEL, str(self._tijd(20, 0).timestamp()))
        self._gelopen("generate_invoices", self._tijd(28, 6, 6))
        self.assertNotIn("generate_invoices", svc.achterstallig(planning.HLW, self._tijd(28, 9)))

    def test_maandtaak_niet_achter_midden_in_de_maand(self) -> None:
        self.redis.set(svc.SINDS_SLEUTEL, str(self._tijd(2, 0).timestamp()))
        self.assertNotIn(
            "archiveer_massabalans_periode", svc.achterstallig(planning.HLW, self._tijd(28, 9))
        )

    def test_controle_schrijft_de_uitkomst_voor_de_kwartiercontrole(self) -> None:
        uitkomst = svc.schrijf_controle(planning.HLW, self._tijd(28, 12))
        opgeslagen = json.loads(cast(bytes, self.redis.get(svc.CONTROLE_SLEUTEL)))
        self.assertEqual(opgeslagen, uitkomst)
        self.assertEqual(opgeslagen["profiel"], "hlw")

    def test_geslaagde_planningstaak_wordt_genoteerd(self) -> None:
        with (
            patch("core.services.planning.close_old_connections"),
            patch("core.services.planning.call_command"),
        ):
            svc.voer_planningstaak_uit("cancel_expired_orders")
        self.assertIsNotNone(self.redis.get(f"{svc.LAATST_PREFIX}cancel_expired_orders"))

    def test_mislukte_planningstaak_wordt_niet_genoteerd(self) -> None:
        with (
            patch("core.services.planning.close_old_connections"),
            patch("core.services.planning.call_command", side_effect=ValueError()),
            patch("core.services.planning.meld_afgebroken"),
            self.assertRaises(ValueError),
        ):
            svc.voer_planningstaak_uit("cancel_expired_orders")
        self.assertIsNone(self.redis.get(f"{svc.LAATST_PREFIX}cancel_expired_orders"))

    def test_controle_alleen_via_beat(self) -> None:
        self.assertTrue(planning.taak("planning_controle").alleen_beat)
        self.assertIn("planning_controle", planning.beat_schema(planning.ZELF))


class TijdzonePerSeizoenTest(SimpleTestCase):
    """Koude blik 26 dec 2026 (hoog 1-3): één klok. Beat start elke geldtaak op hetzelfde
    UTC-moment als cron, in winter en zomer, en de controle en het inhalen rekenen met die klok.
    """

    SEIZOENEN = {"winter": (2027, 1, 13), "zomer": (2027, 7, 14)}

    def _moment(self, taak: planning.Taak, dag: tuple[int, int, int]) -> datetime:
        minuut, uur = taak.schema.split()[:2]
        m = int(minuut.split("-")[0].split("/")[0]) if minuut != "*" else 0
        u = int(uur.split(",")[0]) if uur != "*" else 9
        return datetime(*dag, u, m, tzinfo=UTC)

    def _gaat_af_op(self, taak: planning.Taak, moment: datetime) -> bool:
        """Rekent zoals Beat: met zijn eigen klok, ``app.now()`` in ``CELERY_TIMEZONE``."""
        from bakery_backoffice.celery import app

        schema = planning.crontab_voor(taak)
        beat_nu = moment.astimezone(app.timezone)
        schema.nowfun = lambda: beat_nu  # type: ignore[attr-defined]
        vorige = beat_nu - timedelta(minutes=1)
        return bool(schema.is_due(vorige).is_due)  # type: ignore[attr-defined]

    def test_geldtaken_starten_op_het_cron_moment_in_utc(self) -> None:
        geld = [t for t in planning.TAKEN if t.geld and t.schema.split()[4] == "*"]
        self.assertEqual(len(geld), 12)
        for seizoen, dag in self.SEIZOENEN.items():
            for taak in geld:
                moment = self._moment(taak, dag)
                with self.subTest(seizoen=seizoen, taak=taak.naam):
                    self.assertTrue(self._gaat_af_op(taak, moment))
                    self.assertFalse(self._gaat_af_op(taak, moment - timedelta(minutes=2)))

    def test_tegenproef_met_een_nederlandse_klok_schuift_de_factuurrun(self) -> None:
        """Bewijs dat de test hierboven de fout van de koude blik ziet: met Beat op NL-tijd gaat
        de factuurrun niet af op het cron-moment (05:05 UTC in de winter, 04:05 in de zomer)."""
        from zoneinfo import ZoneInfo

        nl = ZoneInfo("Europe/Amsterdam")
        taak = planning.taak("generate_invoices")
        for dag in self.SEIZOENEN.values():
            schema = planning.crontab_voor(taak)
            schema.tz = nl  # type: ignore[attr-defined]
            beat_nu = self._moment(taak, dag).astimezone(nl)
            schema.nowfun = lambda b=beat_nu: b  # type: ignore[attr-defined]
            self.assertFalse(schema.is_due(beat_nu - timedelta(minutes=1)).is_due)  # type: ignore[attr-defined]

    def test_factuurrun_valt_in_het_venster_van_de_bewaking(self) -> None:
        from orders.services.factuurrun_bewaking import RUN_UUR_UTC

        taak = planning.taak("generate_invoices")
        for dag in self.SEIZOENEN.values():
            moment = self._moment(taak, dag)
            self.assertEqual(moment.hour, RUN_UUR_UTC)
            self.assertTrue(self._gaat_af_op(taak, moment))

    def test_dagomzet_op_de_tijd_van_de_thuiscontrole(self) -> None:
        from orders.services.accounting_home_check import DAGOMZET_RUN_UTC

        taak = planning.taak("generate_daily_revenue")
        for dag in self.SEIZOENEN.values():
            moment = datetime.combine(datetime(*dag).date(), DAGOMZET_RUN_UTC, tzinfo=UTC)
            self.assertTrue(self._gaat_af_op(taak, moment))

    def test_herinnering_op_tijd_loopt_met_de_echte_klok(self) -> None:
        taak = planning.taak("send_invoice_reminders")
        for seizoen, dag in self.SEIZOENEN.items():
            moment = self._moment(taak, dag) + timedelta(seconds=5)
            with self.subTest(seizoen=seizoen):
                self.assertFalse(svc.te_laat(taak, moment))
                self.assertTrue(svc.te_laat(taak, moment + timedelta(hours=2)))

    def test_controle_geen_vals_alarm_na_runs_op_tijd(self) -> None:
        redis_ = fakeredis.FakeRedis()
        with patch("core.services.planning._redis", return_value=redis_):
            for seizoen, dag in self.SEIZOENEN.items():
                redis_.flushall()
                nu = datetime(*dag, 12, 10, tzinfo=UTC)
                redis_.set(svc.SINDS_SLEUTEL, str((nu - timedelta(days=60)).timestamp()))
                for taak in planning.taken_voor(planning.HLW):
                    # Laatste geplande moment vóór nu, als run op tijd.
                    stap = nu
                    while stap > nu - timedelta(days=400) and not self._gaat_af_op(taak, stap):
                        stap -= timedelta(minutes=1)
                    with patch("core.services.planning.timezone.now", return_value=stap):
                        svc.noteer_gelopen(taak, 1.0)
                with self.subTest(seizoen=seizoen):
                    self.assertEqual(svc.achterstallig(planning.HLW, nu), [])


class HerhaaldeAfleveringTest(SimpleTestCase):
    """Koude blik middel 5: een bericht dat Redis na een afgebroken run opnieuw aflevert."""

    def test_geldtaak_wordt_niet_herhaald_maar_gemeld(self) -> None:
        with (
            patch("core.services.planning.call_command") as cmd,
            patch("core.services.planning.meld_afgebroken") as meld,
        ):
            uit = svc.voer_planningstaak_uit("generate_invoices", herhaald=True)
        self.assertEqual(uit, "niet herhaald")
        cmd.assert_not_called()
        meld.assert_called_once()

    def test_gewone_taak_loopt_opnieuw_met_logregel(self) -> None:
        with (
            patch("core.services.planning._redis", return_value=None),
            patch("core.services.planning.close_old_connections"),
            patch("core.services.planning.call_command") as cmd,
            patch("core.services.planning.logger") as log,
        ):
            uit = svc.voer_planningstaak_uit("cancel_expired_orders", herhaald=True)
        self.assertEqual(uit, "klaar")
        cmd.assert_called_once()
        self.assertIn("CRON_HERHAALD", [c.args[0] for c in log.warning.call_args_list])

    def test_taak_leest_de_redelivered_vlag(self) -> None:
        from core.tasks import planningstaak

        planningstaak.push_request(delivery_info={"redelivered": True})
        self.addCleanup(planningstaak.pop_request)
        with patch("core.tasks.voer_planningstaak_uit", return_value="klaar") as uit:
            planningstaak("generate_invoices")
        uit.assert_called_once_with("generate_invoices", herhaald=True)


class CronRunWordtGenoteerdTest(SimpleTestCase):
    """Koude blik middel 4: de controle kent ook de cron-runs (na terugrollen geen vals alarm)."""

    def setUp(self) -> None:
        self.redis = fakeredis.FakeRedis()
        patcher = patch("core.services.planning._redis", return_value=self.redis)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_geslaagde_cron_run_noteert_beide_tijden_van_dezelfde_regel(self) -> None:
        argv = ["manage.py", "run_cron", "check_tenant_heartbeat"]
        with patch("core.management.commands.run_cron.execute_from_command_line"):
            RunCronCommand().run_from_argv(argv)
        for naam in ("check_tenant_heartbeat@11", "check_tenant_heartbeat@17"):
            self.assertIsNotNone(self.redis.get(f"{svc.LAATST_PREFIX}{naam}"))

    def test_noteer_cron_run_alleen_voor_dezelfde_regel(self) -> None:
        svc.noteer_cron_run(["cleanup_old_activity_logs", "--apply"])
        svc.noteer_cron_run(["cleanup_old_activity_logs"])  # zonder --apply: geen taak
        self.assertIsNotNone(self.redis.get(f"{svc.LAATST_PREFIX}cleanup_old_activity_logs"))
        self.redis.flushall()
        svc.noteer_cron_run(["cleanup_old_activity_logs"])
        self.assertIsNone(self.redis.get(f"{svc.LAATST_PREFIX}cleanup_old_activity_logs"))

    def test_mislukte_cron_run_noteert_niets(self) -> None:
        argv = ["manage.py", "run_cron", "generate_invoices"]
        with (
            patch(
                "core.management.commands.run_cron.execute_from_command_line",
                side_effect=SystemExit(1),
            ),
            self.assertRaises(SystemExit),
        ):
            RunCronCommand().run_from_argv(argv)
        self.assertIsNone(self.redis.get(f"{svc.LAATST_PREFIX}generate_invoices"))

    def test_jaartaak_blijft_een_jaar_bewaard(self) -> None:
        svc.noteer_gelopen(planning.taak("check_schoolvakantie_data"), 1.0)
        ttl = cast(int, self.redis.ttl(f"{svc.LAATST_PREFIX}check_schoolvakantie_data"))
        self.assertGreater(ttl, 366 * 86400)

    def test_te_late_herinnering_wordt_niet_genoteerd(self) -> None:
        laat = datetime(2027, 1, 13, 20, 30, tzinfo=UTC)
        with (
            patch("core.services.planning.timezone.now", return_value=laat),
            patch("core.services.planning.call_command") as cmd,
        ):
            self.assertEqual(svc.voer_planningstaak_uit("send_baking_reminders"), "te laat")
        cmd.assert_not_called()
        self.assertIsNone(self.redis.get(f"{svc.LAATST_PREFIX}send_baking_reminders"))

    def test_backupcontrole_krijgt_de_gewone_limiet(self) -> None:
        self.assertEqual(svc.limiet_voor(["check_backup_freshness", "--max-age-hours", "2"]), 1800)
