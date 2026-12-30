"""Guardrail checks: verificeer dat preventie-infrastructuur correct is ingezet.

Controleert:
- Ongescoopte tenant-queries (via audit_checks.tenant_scoping, de bron van waarheid)
- DRF DEFAULT_PERMISSION_CLASSES
- Content Security Policy header
- Secure cookies
- Form infrastructure (TenantForm, SanitizedHTMLField, DutchDecimalField)
"""

from __future__ import annotations

from pathlib import Path

from .base import Category, CheckMeta, Finding, Severity

meta = CheckMeta(
    id="guardrails",
    name="Guardrail Checks",
    version="1.1",
    weight=2.0,
    category=Category.GUARDRAIL,
    description="Verificeert security-infrastructuur: tenant-scoping, DRF permissions, CSP, cookies, forms",
)


def run(base_dir: Path, apps: list[str]) -> list[Finding]:
    """Check of preventie-infrastructuur correct is ingezet."""
    # Importeer Django componenten alleen als Django beschikbaar is
    try:
        from django.conf import settings as django_settings
    except Exception:
        return [
            Finding(
                check_id="guardrails:django",
                title="Django niet beschikbaar",
                description="Guardrail checks vereisen een werkende Django omgeving",
                severity=Severity.INFO,
                category=Category.GUARDRAIL,
            )
        ]

    findings: list[Finding] = []

    # 1. Check: ongescoopte tenant-queries (statische bron van waarheid).
    #
    # De vroegere "mist SafeTenantManager"-check is verwijderd: SafeTenantManager
    # is runtime kapot (blokkeert niets, zie core/managers.py) en flagde alle 43
    # tenant-modellen als HIGH - puur vals vertrouwen, want aanzetten helpt niet.
    # Tenant-scoping wordt nu statisch bewaakt door audit_checks.tenant_scoping
    # (zelfde module als de test-tijd gate). Hier rapporteren we diezelfde
    # violations op het audit-dashboard, zodat de boodschap consistent is.
    from audit_checks.tenant_scoping import scan_tree, tenant_model_names

    for violation in scan_tree(base_dir, tenant_model_names()):
        findings.append(
            Finding(
                check_id="guardrails:tenant_scoping",
                title=(f"Ongescoopte tenant-query: {violation.model}.objects.{violation.method}"),
                description=(
                    f"{violation.filename}:{violation.line} queryt {violation.model} zonder "
                    "tenant-scoping. Gebruik .for_tenant(tenant) of tenant=, of markeer een "
                    "bewust-veilig geval met '# tenant-unscoped: <reden>'. Zie "
                    "docs/features/tenant-scoping-guardrail.md."
                ),
                severity=Severity.HIGH,
                category=Category.GUARDRAIL,
                file=violation.filename,
                line=violation.line,
            )
        )

    # 2. Check: DRF DEFAULT_PERMISSION_CLASSES
    drf_config = getattr(django_settings, "REST_FRAMEWORK", {})
    if not drf_config.get("DEFAULT_PERMISSION_CLASSES"):
        findings.append(
            Finding(
                check_id="guardrails:drf_permissions",
                title="Geen DRF DEFAULT_PERMISSION_CLASSES",
                description="Endpoints zijn open by default zonder expliciete permissions",
                severity=Severity.CRITICAL,
                category=Category.GUARDRAIL,
                app="api",
            )
        )

    # 3. Check: CSP header
    if not getattr(django_settings, "CSP_HEADER", ""):
        findings.append(
            Finding(
                check_id="guardrails:csp_header",
                title="Geen Content Security Policy",
                description="XSS heeft onbeperkte impact zonder CSP header",
                severity=Severity.MEDIUM,
                category=Category.GUARDRAIL,
                app="core",
            )
        )

    # 4. Check: SECURE_COOKIES
    if not getattr(django_settings, "SECURE_COOKIES", False):
        findings.append(
            Finding(
                check_id="guardrails:secure_cookies",
                title="SECURE_COOKIES is False",
                description="Cookies gaan over HTTP - session hijacking risico",
                severity=Severity.MEDIUM,
                category=Category.GUARDRAIL,
                app="core",
            )
        )

    # 5. Check: Form infrastructure
    form_infra_files = ["core/forms.py", "core/fields.py"]
    missing = [f for f in form_infra_files if not (base_dir / f).exists()]
    for f in missing:
        findings.append(
            Finding(
                check_id="guardrails:form_infrastructure",
                title=f"Ontbrekend: {f}",
                description="Form base classes niet beschikbaar - kan input niet veilig valideren",
                severity=Severity.HIGH,
                category=Category.GUARDRAIL,
                file=f,
                app="core",
            )
        )

    return findings
