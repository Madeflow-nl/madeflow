"""Token voor de link "wachtwoord vergeten" van een medewerker: één uur geldig.

Een eigen soort naast het uitnodigingstoken (`default_token_generator`, drie dagen).
De twee zijn niet uitwisselbaar: elk heeft een eigen `key_salt`, dus de handtekening
van het ene klopt nooit voor het andere. De instelroute
(`accounts.views.backoffice_crud.render_staff_password_set`) probeert beide.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils import timezone
from django.utils.http import base36_to_int

if TYPE_CHECKING:
    from django.contrib.auth.models import User


class StaffForgotTokenGenerator(PasswordResetTokenGenerator):
    """Maakt en toetst het vergeten-token van een medewerker.

    Contract:
    - `make_token(user)`: token met het tijdstip van nu (UTC) erin, ondertekend met
      `SECRET_KEY` en de eigen salt. Bevat geen adres en geen bakkerij.
    - `check_token(user, token)`: True alleen als de handtekening klopt voor deze
      gebruiker in zijn huidige toestand (wachtwoord, laatste login, adres) EN het
      token hooguit `TIMEOUT` seconden oud is. Na het instellen van een wachtwoord
      is het token dus ongeldig (eenmalig).
    - Fail-closed: een leeg, onleesbaar of gemanipuleerd token, of een tijdstip in
      de toekomst, geeft False. Raist nooit.

    De controle op "actieve medewerker van deze bakkerij" zit niet hier maar in de
    instelroute; dit is alleen de tokenberekening.
    """

    # Vaste tekst, geen geheim: de sleutel is SECRET_KEY.
    key_salt = "core.services.staff_forgot_token.StaffForgotTokenGenerator"
    TIMEOUT = 3600

    def _now(self) -> datetime:
        # UTC via Django's klok: geen sprong van een uur bij zomer- en wintertijd
        # (bij een geldigheid van één uur zou die de link direct ongeldig maken of
        # twee uur laten leven), en in tests vast te zetten met FrozenTimeMixin.
        return timezone.now().astimezone(UTC).replace(tzinfo=None)

    def check_token(self, user: User | None, token: str | None) -> bool:
        # audit: geen gebruikersactie - tokenberekening
        if not super().check_token(user, token):
            return False
        try:
            timestamp = base36_to_int(str(token).split("-")[0])
        except ValueError:
            return False
        age = self._num_seconds(self._now()) - timestamp
        return 0 <= age <= self.TIMEOUT


staff_forgot_token_generator = StaffForgotTokenGenerator()
