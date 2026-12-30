/* Pin Vandaag-blok in de pinterminal-kaart (instellingen → betalingen, PV_7b).
 *
 * Alpine-component naast pinterminalCard. De sleutel gaat alleen naar de server en
 * komt nooit terug; na opslaan herlaadt de pagina zodat de staat (badge, hint,
 * koppelformulier) van de server komt.
 */
(function () {
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

    function csrfToken() {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }

    function post(url, body) {
        return fetch(url, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin',
            body: body
        }).then(function (r) {
            return r.json().then(function (d) { return { ok: r.ok, data: d }; });
        });
    }

    document.addEventListener('alpine:init', function () {
        Alpine.data('pinvandaagBlok', function () {
            return {
                sleutel: '',
                controleTerminal: '',
                fout: '',
                bezig: false,
                locations: [],
                terminal: { terminal_id: '', label: '', location: null },
                koppelFout: '',
                koppelBezig: false,
                init: function () {
                    var el = document.getElementById('pinterminal-locations');
                    try { this.locations = el ? JSON.parse(el.textContent) : []; } catch (e) { this.locations = []; }
                    this.terminal.location = this.locations.length ? this.locations[0].id : null;
                },
                koppel: function () {
                    var self = this;
                    if (self.koppelBezig) return;
                    self.koppelBezig = true;
                    self.koppelFout = '';
                    post(self.$root.dataset.koppelUrl, new URLSearchParams(self.terminal))
                        .then(function (res) {
                            if (res.ok) {
                                showToast('success', gettext('Terminal gekoppeld'));
                                window.location.reload();
                            } else {
                                self.koppelFout = res.data.error || gettext('Koppelen mislukt');
                            }
                        })
                        .catch(function () { self.koppelFout = gettext('Koppelen mislukt'); })
                        .finally(function () { self.koppelBezig = false; });
                },
                ontkoppel: function (event) {
                    var btn = event.currentTarget;
                    if (!window.confirm(gettext('Weet je zeker dat je deze terminal wilt ontkoppelen?'))) return;
                    var card = btn.closest('.location-card');
                    post(btn.dataset.url, new URLSearchParams())
                        .then(function (res) {
                            if (res.ok) {
                                if (card) card.remove();
                                showToast('success', gettext('Terminal ontkoppeld'));
                            } else {
                                showToast('error', res.data.error || gettext('Ontkoppelen mislukt'));
                            }
                        })
                        .catch(function () { showToast('error', gettext('Ontkoppelen mislukt')); });
                },
                opslaan: function () {
                    var self = this;
                    if (!self.sleutel || !self.controleTerminal || self.bezig) return;
                    self.bezig = true;
                    self.fout = '';
                    var velden = { api_key: self.sleutel, terminal_id: self.controleTerminal };
                    post(self.$root.dataset.sleutelUrl, new URLSearchParams(velden))
                        .then(function (res) {
                            if (res.ok) {
                                self.sleutel = '';
                                showToast('success', gettext('Pin Vandaag accepteert deze sleutel. Hij is opgeslagen.'));
                                window.location.reload();
                            } else {
                                self.fout = res.data.error || gettext('Opslaan mislukt');
                            }
                        })
                        .catch(function () { self.fout = gettext('Opslaan mislukt'); })
                        .finally(function () { self.bezig = false; });
                }
            };
        });
    });
})();
