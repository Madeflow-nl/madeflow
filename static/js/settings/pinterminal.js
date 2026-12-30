/* Pinterminal-koppel-sectie (instellingen → betalingen, mollie-pinterminal COMMIT_5).
 *
 * Alpine-component, spiegelt mollieCard (_card_mollie_connect.html): CSRF via het
 * pagina-token, feedback via showToast. "Zoek mijn terminals" laadt de lijst zonder
 * paginaherlaad; koppelen/ontkoppelen geven inline feedback (ook geen reload). De
 * statusbadges van al gekoppelde terminals komen server-side uit de lokale DB.
 */
(function () {
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

    function csrfToken() {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }

    function readJson(id) {
        var el = document.getElementById(id);
        if (!el) return [];
        try { return JSON.parse(el.textContent); } catch (e) { return []; }
    }

    function postHeaders() {
        return {
            'X-CSRFToken': csrfToken(),
            'X-Requested-With': 'XMLHttpRequest'
        };
    }

    document.addEventListener('alpine:init', function () {
        Alpine.data('pinterminalCard', function () {
            return {
                loading: false,
                found: [],
                locations: [],
                coupledIds: [],
                init: function () {
                    this.locations = readJson('pinterminal-locations');
                    this.coupledIds = readJson('pinterminal-coupled-ids');
                },
                zoek: function () {
                    var self = this;
                    self.loading = true;
                    fetch(self.$root.dataset.discoverUrl, {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin'
                    })
                        .then(function (r) {
                            return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                        })
                        .then(function (res) {
                            if (!res.ok) {
                                self.found = [];
                                showToast('error', res.data.error || gettext('Zoeken mislukt'));
                                return;
                            }
                            var first = self.locations.length ? self.locations[0].id : null;
                            self.found = (res.data.terminals || []).map(function (t) {
                                return Object.assign({}, t, { locationId: first, gekoppeld: false, busy: false });
                            });
                            if (!self.found.length) {
                                showToast('success', gettext('Geen terminals gevonden op je Mollie-account.'));
                            }
                        })
                        .catch(function () { showToast('error', gettext('Zoeken mislukt')); })
                        .finally(function () { self.loading = false; });
                },
                koppel: function (t) {
                    var self = this;
                    t.busy = true;
                    var body = new URLSearchParams({ terminal_id: t.terminal_id, location: t.locationId });
                    fetch(self.$root.dataset.koppelUrl, {
                        method: 'POST',
                        headers: postHeaders(),
                        credentials: 'same-origin',
                        body: body
                    })
                        .then(function (r) {
                            return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                        })
                        .then(function (res) {
                            if (res.ok) {
                                t.gekoppeld = true;
                                if (self.coupledIds.indexOf(t.terminal_id) === -1) {
                                    self.coupledIds.push(t.terminal_id);
                                }
                                showToast('success', gettext('Terminal gekoppeld'));
                            } else {
                                showToast('error', res.data.error || gettext('Koppelen mislukt'));
                            }
                        })
                        .catch(function () { showToast('error', gettext('Koppelen mislukt')); })
                        .finally(function () { t.busy = false; });
                },
                ontkoppel: function (event) {
                    var btn = event.currentTarget;
                    if (!window.confirm(gettext('Weet je zeker dat je deze terminal wilt ontkoppelen?'))) return;
                    var card = btn.closest('.location-card');
                    fetch(btn.dataset.url, {
                        method: 'POST',
                        headers: postHeaders(),
                        credentials: 'same-origin'
                    })
                        .then(function (r) {
                            if (r.ok) {
                                if (card) card.remove();
                                showToast('success', gettext('Terminal ontkoppeld'));
                            } else {
                                showToast('error', gettext('Ontkoppelen mislukt'));
                            }
                        })
                        .catch(function () { showToast('error', gettext('Ontkoppelen mislukt')); });
                }
            };
        });
    });
})();
