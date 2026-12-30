"""Plan één rekenweg: meten wat scherm, standaardbatch en werkvel per recept afwegen.

Gebruik:
    python manage.py recept_rekenweg meet --tenant <slug>
    python manage.py recept_rekenweg meet --tenant <slug> --json ~/madeflow-proefsets/<datum>/<slug>.json
    python manage.py recept_rekenweg vergelijk voor.json na.json
    python manage.py recept_rekenweg vul --tenant <slug> [--alleen-afwijkend]
    python manage.py recept_rekenweg omzetten --tenant <slug> [--schrijf --door <gebruikersnaam>]

``meet`` en ``vergelijk`` lezen alleen. ``vul`` zet ``Recipe.batch_g`` op wat het scherm toont,
waar het leeg is of (met de vlag) afwijkt, met een regel in de audit trail per recept (R3).
``omzetten`` zet elk deeg dat niet eenduidig is om naar een rekenwijze (R7c deel 1); zonder
``--schrijf`` een droogloop in een teruggedraaide transactie, met de meting per recept; met
``--schrijf`` staat ``--door`` (wie het draait) bij elk omgezet recept in de audit trail. Zonder ``--json`` alleen de samenvatting en de ids met verschil. De JSON bevat
receptnamen en grammen van de bakkerij en hoort buiten de repo; een pad in de repo wordt
geweigerd. ``vergelijk`` eindigt met exit 1 bij verschil. Runbook:
``docs/runbooks/recept-rekenweg-meten.md``.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.services.calc.batch_vullen import vul_bakkerij
from recipes.services.omzetting_bakkerij import SchermVerschuift, zet_bakkerij_om
from recipes.services.omzetting_per_vorm import GRENS, Omzetting
from recipes.services.rekenweg_afnemers import vergelijk_metingen
from recipes.services.rekenweg_meting import meet_rekenweg, reken_snapshots


def _omzet_regel(u: Omzetting) -> str:
    """Eén regel van ``omzetten`` per recept: vorm, wat er gebeurde, de meting en de batch."""
    status = "omgezet" if u.omgezet else "overgeslagen"
    if u.niet_te_meten:
        status += ", scherm na de omzetting niet te rekenen"
    regel = (
        f"  {u.recept_id} vorm {u.vorm or '-'} {status}: {u.reden}; scherm max"
        f" {u.max_verschil_g} g; eenduidig {'ja' if u.eenduidig else 'nee'};"
        f" batch {u.batch_voor} -> {u.batch_na}"
    )
    if u.genest_g > GRENS:
        regel += f"; binnen een geneste tak {u.genest_g} g ({u.genest_regel})"
    return regel


def _binnen_repo(pad: Path) -> bool:
    repo = Path(settings.BASE_DIR).resolve()
    return pad.resolve() == repo or repo in pad.resolve().parents


class Command(BaseCommand):
    help = "Meet per recept scherm, standaardbatch en het echte werkvel (alleen lezen)."

    def add_arguments(self, parser: CommandParser) -> None:
        sub = parser.add_subparsers(dest="actie", required=True)
        meet = sub.add_parser("meet", help="Meet alle actieve recepten van een bakkerij.")
        meet.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        meet.add_argument(
            "--afnemers",
            action="store_true",
            help="Leg ook vast wat elke afnemer toont (standaard aan met --json).",
        )
        meet.add_argument(
            "--snapshots-rekenen",
            action="store_true",
            help="Reken ook elke proef en geplande versie door (schrijft teruggedraaid; alleen lokaal).",
        )
        meet.add_argument(
            "--json", dest="json_pad", help="Pad voor de volledige meting (buiten de repo)."
        )

        vul = sub.add_parser("vul", help="Zet batch_g op wat het scherm toont (schrijft).")
        vul.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        vul.add_argument(
            "--alleen-afwijkend",
            action="store_true",
            help="Ook een gevuld batch_g dat afwijkt van het scherm rechtzetten.",
        )

        omzetten = sub.add_parser(
            "omzetten",
            help="Zet elk deeg dat niet eenduidig is om naar een rekenwijze (standaard droogloop).",
        )
        omzetten.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        omzetten.add_argument(
            "--schrijf", action="store_true", help="Schrijf echt (anders teruggedraaid)."
        )
        omzetten.add_argument(
            "--door",
            help="Gebruikersnaam van wie omzet; verplicht met --schrijf (audit trail).",
        )

        vergelijk = sub.add_parser("vergelijk", help="Vergelijk twee metingen.")
        vergelijk.add_argument("voor")
        vergelijk.add_argument("na")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["actie"] == "vergelijk":
            self._vergelijk(Path(options["voor"]).expanduser(), Path(options["na"]).expanduser())
            return
        if options["actie"] == "omzetten":
            self._omzetten(options["tenant"], options["schrijf"], options.get("door"))
            return
        if options["actie"] == "vul":
            self._vul(options["tenant"], options["alleen_afwijkend"])
            return
        self._meet(
            options["tenant"],
            options.get("json_pad"),
            options["snapshots_rekenen"],
            afnemers=options["afnemers"] or bool(options.get("json_pad")),
        )

    def _vul(self, slug: str, alleen_afwijkend: bool) -> None:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Onbekende bakkerij: {slug}")
        gewijzigd = vul_bakkerij(tenant, alleen_afwijkend=alleen_afwijkend)
        self.stdout.write(f"batch_g gevuld: {len(gewijzigd)} recepten {gewijzigd}")

    def _omzetten(self, slug: str, schrijf: bool, door: str | None = None) -> None:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Onbekende bakkerij: {slug}")
        actor = None
        if door:
            actor = get_user_model().objects.filter(username=door, is_active=True).first()
            if actor is None:
                raise CommandError(f"Onbekende gebruiker: {door}")
        elif schrijf:
            # Koude blik dff5e9997 L3: wie omzette stond niet in de audit trail.
            raise CommandError("Met --schrijf hoort --door <gebruikersnaam> (audit trail).")
        try:
            uitkomsten = zet_bakkerij_om(tenant, schrijf=schrijf, actor=actor)
        except SchermVerschuift as exc:
            self._omzet_regels(exc.uitkomsten)
            raise CommandError(f"Niets geschreven. {exc}") from exc
        self._omzet_regels(uitkomsten)
        self.stdout.write("geschreven" if schrijf else "droogloop: niets geschreven")

    def _omzet_regels(self, uitkomsten: list[Omzetting]) -> None:
        for u in uitkomsten:
            if u.omgezet or u.verschuift or u.vorm or u.blijft_staan:
                self.stdout.write(_omzet_regel(u))
        per_vorm = Counter(u.vorm for u in uitkomsten if u.omgezet)
        groot = max((u.max_verschil_g for u in uitkomsten), default=0)
        genest = max((u.genest_g for u in uitkomsten), default=0)
        # Ook wat in geen besloten vorm past of niet door te rekenen is (koude blik dff5e9997 L2).
        overgeslagen = sum(1 for u in uitkomsten if u.blijft_staan or (u.vorm and not u.omgezet))
        self.stdout.write(
            "omgezet: "
            + ", ".join(
                f"vorm {v} {per_vorm[v]}" for v in ("1", "1b", "2", "3", "4", "5", "6", "leeg")
            )
            + f"; overgeslagen {overgeslagen}; scherm max {groot} g; genest max {genest} g;"
            f" verschuift: {sum(u.verschuift for u in uitkomsten)}"
        )

    def _vergelijk(self, voor: Path, na: Path) -> None:
        try:
            verschillen = vergelijk_metingen(
                json.loads(voor.read_text()), json.loads(na.read_text())
            )
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        for v in verschillen:
            self.stdout.write(f"{v.recept} | {v.veld} | {v.oud} -> {v.nieuw}")
        recepten = len({v.recept for v in verschillen})
        afnemers = sum(1 for v in verschillen if v.veld.startswith("afnemer "))
        self.stdout.write(f"verschil: {recepten} recepten, {afnemers} afnemerwaarden")
        if verschillen:
            raise CommandError(f"{len(verschillen)} verschillen.", returncode=1)

    def _meet(
        self,
        slug: str,
        json_pad: str | None,
        snapshots_rekenen: bool = False,
        *,
        afnemers: bool = False,
    ) -> None:
        if snapshots_rekenen and not settings.DEBUG:
            raise CommandError(
                "--snapshots-rekenen schrijft (teruggedraaid) en mag alleen lokaal of op een "
                "kopie draaien, niet op canary of customers."
            )
        pad = Path(json_pad).expanduser() if json_pad else None
        if pad is not None and _binnen_repo(pad):
            raise CommandError("De meting bevat receptnamen: schrijf hem buiten de repo.")
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Onbekende bakkerij: {slug}")
        meting = meet_rekenweg(tenant, afnemers=afnemers)
        if snapshots_rekenen:
            meting["snapshots_gerekend"] = reken_snapshots(tenant)
        if pad is not None:
            pad.parent.mkdir(parents=True, exist_ok=True)
            pad.write_text(json.dumps(meting, ensure_ascii=False, indent=1))
            self.stdout.write(f"meting -> {pad}")
        rijen = meting["recepten"]
        fouten = [r["id"] for r in rijen if "fout" in r]
        self.stdout.write(f"{len(rijen)} recepten gemeten, {len(fouten)} met fout")
        self.stdout.write(f"zonder batch: {len(meting['zonder_batch'])}")
        for rij in rijen:
            if rij["id"] in meting["verschil"]:
                self.stdout.write(
                    f"  {rij['id']}: scherm {rij.get('scherm_max_g', '-')} g"
                    f" {rij.get('scherm_regel', '')} {rij.get('fout', '')}".rstrip()
                )
        soorten: Counter[str] = Counter()
        for rij in rijen:
            soorten.update(rij.get("vangnet", {}))
        per_soort = ", ".join(f"{k} {v}" for k, v in sorted(soorten.items()))
        self.stdout.write(f"vangnet: {len(meting['vangnet'])} recepten ({per_soort or 'geen'})")
        snap = meting["snapshots"]
        self.stdout.write(f"snapshots oude vorm: {snap['oude_vorm']} van {snap['totaal']}")
        if "snapshots_gerekend" in meting:
            gerekend = meting["snapshots_gerekend"]
            self.stdout.write(
                f"snapshots doorgerekend: {gerekend['doorgerekend']}, fout: {gerekend['fout']}"
            )
        self.stdout.write(f"batch_g wijkt af van het scherm: {len(meting['batch_g_wijkt_af'])}")
        self.stdout.write(f"verschil: {len(meting['verschil'])} recepten")
