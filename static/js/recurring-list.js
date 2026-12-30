/* ───────────────────────────────────────────
   Herhalingen-overzicht – Alpine.js component
   /herhalingen/
   Zijpaneel dat het detailfragment van één vaste afspraak ophaalt
   (/herhalingen/<id>/paneel/). De lijst zelf blijft server-rendered;
   alleen het paneel komt via fetch, naar het model van ingredient-manager.js.
   Breidt de gedeelde recurringList()-component uit webshop/recurring.js uit
   (acties: pauzeren, stoppen, betaalwijze, mail opnieuw), zodat rij, kebab
   en paneel in één Alpine-scope leven. Laadvolgorde: eerst recurring.js.
   ─────────────────────────────────────────── */

window.recurringOverview = function () {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    // De wijzig-modal (schil, kiezer) komt uit recurring-wijzig.js, gedeeld met de klantkaart.
    var base = Object.assign(window.recurringList(), window.recurringWijzigSchil());
    return Object.assign(base, {
        qvOpen: false,
        qvLoading: false,
        qvHtml: '',
        qvTitle: '',
        qvError: '',
        qvId: null,
        _returnFocus: null,

        openQuickView: function (id, rowEl) {
            var self = this;
            this._returnFocus = rowEl || document.activeElement;
            this.qvId = id;
            this.qvOpen = true;
            this.qvLoading = true;
            this.qvError = '';
            this.qvHtml = '';
            this.qvTitle = '';

            fetch('/herhalingen/' + id + '/paneel/', {
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            })
                .then(function (resp) {
                    // Een verlopen sessie geeft een 302 naar de login; fetch volgt die en
                    // meldt dan gewoon 200. Zonder deze check landt de loginpagina in het paneel.
                    if (resp.redirected) throw new Error('sessie-verlopen');
                    if (!resp.ok) throw new Error('status ' + resp.status);
                    return resp.text();
                })
                .then(function (html) {
                    // Een latere klik wint: het antwoord van een oudere fetch negeren.
                    if (self.qvId !== id) return;
                    var tmp = document.createElement('div');
                    tmp.innerHTML = html;
                    var root = tmp.querySelector('[data-rec-qv]');
                    // Geen fragment-wortel = geen paneelinhoud; nooit iets anders dan het fragment tonen.
                    if (!root) throw new Error('geen-fragment');
                    self.qvTitle = root.getAttribute('data-customer-name') || '';
                    self.qvHtml = html;
                    self.qvLoading = false;
                    self.$nextTick(function () {
                        if (self.$refs.qvClose) self.$refs.qvClose.focus();
                    });
                })
                .catch(function (err) {
                    if (self.qvId !== id) return;
                    self.qvLoading = false;
                    self.qvHtml = '';
                    self.qvError = (err && err.message === 'sessie-verlopen')
                        ? gettext('Je sessie is verlopen. Laad de pagina opnieuw en probeer het nog eens.')
                        : gettext('Kon de afspraak niet laden. Probeer het opnieuw.');
                });
        },

        // Eenmalige extra weghalen vanuit het paneel (bestaand DELETE-endpoint, geen mail).
        // Daarna de pagina herladen, zoals Stoppen: ook het "+"-chipje op de rij klopt dan.
        haalExtraWeg: function (scheduleId, extraId, bevestig) {
            if (!window.confirm(bevestig)) return;
            window.recurringApiCall(
                'DELETE', '/api/order-schedules/' + scheduleId + '/extra-lines/' + extraId + '/', null
            )
                .then(function (response) {
                    if (response.ok) {
                        window.location.reload();
                        return;
                    }
                    if (response.status === 409) {
                        window.alert(gettext('Weghalen lukte niet: deze extra ligt al vast in de bestelling. Pas de bestelling zelf aan via "Open bestelling".'));
                        return;
                    }
                    return window.recurringFormatError(response).then(function (msg) {
                        window.alert(zin(gettext('Weghalen mislukt: %(fout)s'), { fout: msg }));
                    });
                })
                .catch(function () {
                    window.alert(gettext('Weghalen mislukt: geen verbinding. Probeer het opnieuw.'));
                });
        },

        closeQuickView: function () {
            if (!this.qvOpen) return;
            this.qvOpen = false;
            this.qvId = null;
            this.qvHtml = '';
            this.qvError = '';
            var back = this._returnFocus;
            this._returnFocus = null;
            if (back && typeof back.focus === 'function') back.focus();
        }
    });
};
