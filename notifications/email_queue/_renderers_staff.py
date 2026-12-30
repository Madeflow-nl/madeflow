"""Queue-renderers voor mails aan medewerkers.

`render_staff_password_forgot`: de mail "wachtwoord vergeten" (NL-4). De aanvraag
(`core.services.staff_password_forgot`) zet alleen een `staff_id` in de wachtrij; de
link van één uur wordt hier gemaakt, in de worker, en staat dus nooit in een taakargument.
"""

from __future__ import annotations

from typing import Any


def render_staff_password_forgot(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Render de mail met een nieuwe wachtwoordlink voor één medewerker.

    Contract:
    - `context_ids["staff_id"]` is de pk van een `TenantStaff` van `tenant_id`. De
      medewerker wordt binnen die bakkerij gezocht; een andere bakkerij, een onbekende
      of een ongeldige pk geeft `MailPermanent` (geen mail, geen retry).
    - De toets op actief (`TenantStaff.is_active` en `User.is_active`) gebeurt hier
      opnieuw: wie tussen de aanvraag en het verzenden is gedeactiveerd krijgt geen
      mail (`MailPermanent`). Fail-closed, vóór er een token bestaat.
    - De link komt uit `_staff_token_url` met het vergeten-token (één uur, eenmalig) en
      wijst per rol naar de kassa of de backoffice.
    - Teksten en onderwerp in de presentatietaal van de mail (de vastgelegde taal van de
      medewerker); daarbuiten Nederlands, nooit de taal van een verzoek.
    - Geeft `(onderwerp, html, platte tekst, afzender)`; verstuurt zelf niets.
    """
    from django.template.loader import render_to_string
    from django.utils.translation import gettext
    from django.utils.translation import override as translation_override

    from branding.models import BrandKit
    from core.models import TenantStaff
    from core.services.staff_forgot_token import (
        StaffForgotTokenGenerator,
        staff_forgot_token_generator,
    )
    from core.services.staff_service import _staff_token_url
    from notifications.context import _build_brand_context
    from notifications.email_queue.render_language import huidige_presentatietaal
    from notifications.exceptions import MailPermanent
    from notifications.services import _get_from_email, html_to_plain_text

    staff_id = context_ids.get("staff_id")
    if type(staff_id) is not int:
        raise MailPermanent("staff_password_forgot renderer needs context_ids['staff_id']")

    staff = (
        TenantStaff.objects.select_related("user", "tenant")
        .filter(tenant_id=tenant_id, pk=staff_id)
        .first()
    )
    if staff is None:
        raise MailPermanent(f"staff_password_forgot: staff {staff_id} not found in tenant")
    if staff.tenant_id != tenant_id:
        raise MailPermanent(
            f"staff_password_forgot: tenant mismatch (expected {tenant_id}, got {staff.tenant_id})"
        )
    if not (staff.is_active and staff.user.is_active):
        raise MailPermanent(f"staff_password_forgot: staff {staff_id} is not active")

    tenant = staff.tenant
    set_password_url, _hours = _staff_token_url(
        staff,
        tenant,
        token_generator=staff_forgot_token_generator,
        timeout_seconds=StaffForgotTokenGenerator.TIMEOUT,
    )
    with translation_override(huidige_presentatietaal()):
        subject = gettext("Nieuw wachtwoord instellen voor %(bakkerij)s") % {
            "bakkerij": tenant.name
        }

    user = staff.user
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": subject,
            "preheader": subject,
            # Nooit een lege aanhef: voornaam, anders de volle naam, anders het adres.
            "name": user.first_name or user.get_full_name() or user.email,
            "set_password_url": set_password_url,
        }
    )
    html_body = render_to_string("emails/staff_password_forgot.html", context)
    return subject, html_body, html_to_plain_text(html_body), _get_from_email(tenant)
