# Audit-log

## Wat het doet

`core.AuditLog` is een **generieke mutatie-historie**: één tabel die acties op meerdere domeinen kan loggen. Sinds COMMIT_11 (2026-05-16) wordt deze gebruikt voor het orders-domein (line-mutaties, datum/locatie-wijzigingen). Toekomstige domeinen: schedules (COMMIT_20), klant-profile/branding (later).

Een `AuditLog`-record vangt:

- **Wie**: `actor_user` (FK auth.User, nullable voor system-acties) + `actor_type` (TextChoices: `customer` / `staff` / `system` / `api`).
- **Wat**: `action` CharField (bv. `line_added`, `pickup_date_changed`, `line_quantity_changed`).
- **Op welk object**: `target` via `GenericForeignKey` (target_content_type + target_id) - werkt op elk Django-model.
- **Wat veranderde**: `field_changes` JSONField met domein-specifieke delta-data, bv. `{"pickup_date": {"old": "2026-05-16", "new": "2026-05-18"}}`.
- **Wanneer**: `timestamp` auto_now_add.

Plus een **eigen `tenant`-FK** (niet via `target.tenant`-join). Reden: scoping moet kunnen werken zelfs als het target-object verwijderd wordt en de GenericFK dangling raakt.

Geen IP-adres of user-agent (privacy-besluit, zie PLAN_ORDER_WIJZIGING beslissing 10).

## Hoe het wordt geschreven

**Niet** rechtstreeks `AuditLog.objects.create()` aanroepen. Gebruik per-domein-helpers:

- `orders/services/audit.py`:
  - `log_order_line_added(order, line, actor_user=None, actor_type=ActorType.SYSTEM)`
  - `log_order_line_removed(order, removed_line_data, ...)`
  - `log_order_line_quantity_changed(order, line, old_qty, new_qty, ...)`
  - `log_pickup_date_changed(order, old_date, new_date, ...)`
  - `log_pickup_location_changed(order, old_loc, new_loc, ...)`

Aangeroepen vanuit `OrderEditService.update_order_lines/add_order_line` en `update_pickup_date`. Caller (view) kan `actor_user` en `actor_type` doorgeven; defaults zijn `None`/`system` voor backward-compat.

## Hoe je het leest

- **Admin**: `/admin/core/auditlog/` - read-only, met filters op tenant/actor_type/action en search op action/target_id.
- **Code**: `AuditLog.objects.for_tenant(tenant).filter(target_content_type=ct, target_id=order.pk).order_by("-timestamp")` - tenant-scoped via `TenantQuerySet.as_manager()`.
- **Per-target**: gebruik de index `auditlog_tenant_target_idx` voor snelle lookups op een specifiek object.

## Hoe je het test

```
python manage.py test core.tests_audit_log --keepdb -v0
```

Test-namen:
- `AuditLogModelTests.test_audit_log_create_with_generic_fk` - GFK werkt
- `AuditLogModelTests.test_audit_log_actor_type_enum_validates` - choices validation
- `AuditLogTenantIsolationTests.test_audit_log_tenant_isolation` - cross-tenant isolation via for_tenant()
- `OrderAuditHelpersTests.test_log_order_line_added_helper_writes_correct_action`
- `OrderAuditHelpersTests.test_log_pickup_date_changed_helper_records_old_new`

## Wat je hier niet moet doen

- **Niet** een eigen domein-tabel maken (bv. `OrderAuditLog`). Eén generieke tabel houdt admin-overzicht en cross-domein-queries simpel.
- **Niet** rechtstreeks `AuditLog.objects.create()` aanroepen vanuit een view of service buiten de helpers. Helpers zorgen voor consistente `field_changes`-shape per `action`.
- **Niet** IP-adres of user-agent toevoegen aan `field_changes`. Privacy-grens uit plan beslissing 10. Als het later wel gewenst is: aparte commit met DPIA-overweging.
- **Niet** `actor_user` op `auth.User` cascaden bij delete. SET_NULL bewaart de log-history zelfs als het user-account verdwijnt.
- **Niet** historie-rewrite proberen op bestaande orders. Audit start vanaf COMMIT_11 voor nieuwe mutaties. Pre-COMMIT_11 mutaties zijn buiten scope.
