# Tenantgebonden betaalkeys

Tenantbetalingen mogen uitsluitend de Mollie-key van de betreffende tenant gebruiken.
Een globale platformkey is geen fallback voor een ontbrekende tenantconfiguratie.
Expliciete platformbetaling via PaymentService(tenant=None) blijft apart beschikbaar.

Eerste stap: create_order_payment_link stopt zonder eigen tenantkey met None, zonder
providerclient of schrijfactie. Een reeds opgeslagen link wordt idempotent teruggegeven;
die route doet geen providercall en bewijst niet dat de key nog beschikbaar is.
Timeout, bedragen, redirects en bestaande logging blijven ongewijzigd.

Tweede stap: confirm_order_paid_from_mollie geeft zonder eigen tenantkey no_key terug,
zonder providercall, Payment of statustransitie. Een al betaalde order blijft idempotent
already_paid, ook zonder key. De orderwebhook blijft altijd 200 antwoorden.

Derde stap: create_invoice_payment_link geeft zonder eigen tenantkey None terug, zonder
providercall of opgeslagen link. De factuurmail en herinnering gaan dan zonder betaalknop
uit, zoals al gold voor een tenant zonder Mollie; het verzendpad zelf is ongewijzigd.

Vierde stap: confirm_invoice_paid_from_mollie geeft zonder eigen tenantkey no_key terug,
zonder providercall, betaaldmarkering of boekhoudvlag. De invoicewebhook en het
reconcile-command gebruiken deze service en volgen dus mee. De read-only dry-runhelper
van reconcile_invoice_payments (`_mollie_paid_at`) leest sinds D5 (10 nov 2026) ook alleen
de eigen tenantkey; zonder key rapporteert hij `paidAt=nee` zonder providercall. De helptekst van
`Tenant.mollie_api_key` zegt nu "Leeg = geen Mollie-betalingen" (migratie core 0094).

Code: orders/services/order_payment_link.py, orders/services/order_payment_confirm.py,
orders/services/invoice_email.py, orders/services/invoice_payment_confirm.py.
Tests: orders/tests_services_order_payment_link.py, orders/tests_services_order_payment_confirm.py,
orders/tests_invoice_email_service.py, orders/tests_services_invoice_payment_confirm.py,
elk met een globale-key-negatieve test.
Synthetische testkeys, gemockte Mollie, eigen wegwerpdatabase. Geen echte betalingen.
Gewijzigde blobs blijven pending in het publicatieregister. Geen nieuwe UI of gebruikersactie.
Feature-server-E2E van betaalflows blijft vóór merge vereist.
