/**
 * Mail-actie knoppen voor backoffice (Laag 2 van mail-communicatiesysteem).
 *
 * - "Opnieuw versturen" op een mail-regel in de order-mail-tab.
 *   POST /orders/<order_id>/resend-email/ met {"email_type": "..."}.
 * - "Adres reactiveren" naast de Ongeldig-badge in de klant-hero.
 *   POST /customers/api/<customer_id>/reactivate-email/ (geen body).
 *
 * Backend-endpoints + business-rule + activity-log zitten in
 * notifications/services/resend.py (COMMIT_3 + COMMIT_4). Deze file roept ze
 * alleen aan en toont een toast.
 *
 * Aansturing via event-delegation op data-action-attributen, zodat de file
 * one-shot op alle pages werkt zonder per-pagina init-haakjes.
 */
(function () {
    "use strict";

    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands (BO04T063).
    const gettext = window.django && typeof django.gettext === "function" ? django.gettext : function (s) { return s; };
    const zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    function getCsrfToken() {
        const el = document.querySelector("[name=csrfmiddlewaretoken]");
        if (el && el.value) return el.value;
        const match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? match[1] : "";
    }

    function setBusy(btn, busy) {
        if (busy) {
            btn.dataset.originalLabel = btn.textContent;
            btn.disabled = true;
            btn.setAttribute("aria-busy", "true");
            btn.textContent = gettext("Bezig...");
        } else {
            btn.disabled = false;
            btn.removeAttribute("aria-busy");
            if (btn.dataset.originalLabel) {
                btn.textContent = btn.dataset.originalLabel;
                delete btn.dataset.originalLabel;
            }
        }
    }

    function toast(type, message) {
        if (typeof window.showToast === "function") {
            window.showToast(type, message);
        }
    }

    async function postJson(url, body) {
        const init = {
            method: "POST",
            headers: {
                "X-CSRFToken": getCsrfToken(),
                Accept: "application/json",
            },
            credentials: "same-origin",
        };
        if (body !== undefined) {
            init.headers["Content-Type"] = "application/json";
            init.body = JSON.stringify(body);
        }
        const resp = await fetch(url, init);
        let data = null;
        try {
            data = await resp.json();
        } catch (_) {
            data = null;
        }
        return { ok: resp.ok, status: resp.status, data };
    }

    function extractError(data) {
        if (!data) return gettext("Onbekende fout. Probeer het later opnieuw.");
        if (data.detail) return String(data.detail);
        if (data.email_type) {
            return Array.isArray(data.email_type)
                ? String(data.email_type[0])
                : String(data.email_type);
        }
        return gettext("Onbekende fout. Probeer het later opnieuw.");
    }

    async function handleResendClick(btn) {
        const orderId = btn.dataset.orderId;
        const emailType = btn.dataset.emailType;
        if (!orderId || !emailType) return;

        setBusy(btn, true);
        try {
            const result = await postJson(
                "/orders/" + encodeURIComponent(orderId) + "/resend-email/",
                { email_type: emailType }
            );
            if (result.ok) {
                const queued = result.data && result.data.via === "queue";
                toast(
                    "success",
                    queued ? gettext("Mail opnieuw in de wachtrij gezet.") : gettext("Mail opnieuw verstuurd.")
                );
            } else {
                toast("error", zin(gettext("Versturen mislukt: %(fout)s"), { fout: extractError(result.data) }));
            }
        } catch (_) {
            toast("error", gettext("Versturen mislukt door een netwerkfout."));
        } finally {
            setBusy(btn, false);
        }
    }

    async function handleResendInvoiceClick(btn) {
        // Factuur-rij opnieuw versturen via het factuur-eigen pad (force-resend),
        // niet via de order-mail-resend: facturen dragen een PDF en zitten niet in
        // RESENDABLE_EMAIL_TYPES. Owner-only endpoint (de knop toont enkel voor owners).
        const invoiceId = btn.dataset.invoiceId;
        if (!invoiceId) return;

        setBusy(btn, true);
        try {
            const result = await postJson(
                "/orders/facturen/api/" + encodeURIComponent(invoiceId) + "/send/?force=true"
            );
            if (result.ok) {
                toast("success", gettext("Factuur opnieuw verstuurd."));
            } else {
                toast("error", zin(gettext("Versturen mislukt: %(fout)s"), { fout: extractError(result.data) }));
            }
        } catch (_) {
            toast("error", gettext("Versturen mislukt door een netwerkfout."));
        } finally {
            setBusy(btn, false);
        }
    }

    async function handleResendDeadLetterClick(btn) {
        // Niet-verzonden mail (pre-send dead-letter) opnieuw in de wachtrij (COMMIT_5a).
        const failedId = btn.dataset.failedId;
        if (!failedId) return;

        setBusy(btn, true);
        try {
            const result = await postJson(
                "/notifications/dead-letter/" + encodeURIComponent(failedId) + "/resend/"
            );
            if (result.ok) {
                toast("success", gettext("Mail opnieuw in de wachtrij gezet."));
                // Rij weg: hij is opgelost (resolved_at gezet door de service).
                const row = btn.closest("[data-dead-letter-id]");
                if (row) row.remove();
            } else {
                toast("error", zin(gettext("Opnieuw versturen lukte niet: %(fout)s"), { fout: extractError(result.data) }));
                setBusy(btn, false);
            }
        } catch (_) {
            toast("error", gettext("Opnieuw versturen lukte niet door een netwerkfout."));
            setBusy(btn, false);
        }
    }

    async function handleReactivateClick(btn) {
        const customerId = btn.dataset.customerId;
        if (!customerId) return;

        setBusy(btn, true);
        try {
            const result = await postJson(
                "/customers/api/" + encodeURIComponent(customerId) + "/reactivate-email/"
            );
            if (result.ok) {
                toast("success", gettext("Adres gereactiveerd."));
                // Badge + knop weghalen zodat de UI direct klopt.
                const container = btn.parentElement;
                if (container) {
                    const badge = container.querySelector(".badge--danger");
                    if (badge) badge.remove();
                }
                btn.remove();
            } else {
                toast("error", zin(gettext("Kon adres niet reactiveren: %(fout)s"), { fout: extractError(result.data) }));
                setBusy(btn, false);
            }
        } catch (_) {
            toast("error", gettext("Kon adres niet reactiveren door een netwerkfout."));
            setBusy(btn, false);
        }
    }

    document.addEventListener("click", function (event) {
        const target = event.target.closest("[data-action]");
        if (!target) return;
        const action = target.dataset.action;
        if (action === "resend-mail") {
            event.preventDefault();
            handleResendClick(target);
        } else if (action === "resend-invoice") {
            event.preventDefault();
            handleResendInvoiceClick(target);
        } else if (action === "resend-dead-letter") {
            event.preventDefault();
            handleResendDeadLetterClick(target);
        } else if (action === "reactivate-email") {
            event.preventDefault();
            handleReactivateClick(target);
        }
    });
})();
