// Alpine-component voor de grootboek-mapping-editor op het Boekhouding-tab.
// Geextraheerd uit templates/settings/_tab_boekhouding.html zodat de tab-JS op
// één plek leeft (er komt meer boekhoud-functionaliteit aan). Geladen door
// settings.html bij active_tab == 'boekhouding'. Backoffice-JS (beheerde omgeving,
// geen Safari 14-eis). Vereist showToast (static/js/toast.js, geladen in base).
document.addEventListener('alpine:init', function () {
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    Alpine.data('ledgerMappingCard', function () {
        return {
            saving: false,
            refreshing: false,
            // Wordt op true gezet zodra de bakker een dropdown wijzigt; gebruikt om
            // te beslissen of "ververs" eerst een confirm nodig heeft (de reload
            // bij verversen gooit niet-opgeslagen keuzes weg).
            dirty: false,
            save: function () {
                var self = this;
                self.saving = true;
                var mapping = {};
                self.$root.querySelectorAll('select[data-ledger-category]').forEach(function (sel) {
                    mapping[sel.dataset.ledgerCategory] = sel.value;
                });
                // Vaste systeemrekeningen (1300/1600/kas) gaan in dezelfde POST mee.
                self.$root.querySelectorAll('select[data-ledger-system]').forEach(function (sel) {
                    mapping[sel.dataset.ledgerSystem] = sel.value;
                });
                fetch(self.$root.dataset.saveUrl, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    body: JSON.stringify(mapping),
                    credentials: 'same-origin'
                })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.success) {
                        showToast('success', gettext('Grootboek-koppeling opgeslagen'));
                        self.dirty = false;
                    } else {
                        showToast('error', data.error || gettext('Opslaan mislukt'));
                    }
                })
                .catch(function () { showToast('error', gettext('Opslaan mislukt')); })
                .finally(function () { self.saving = false; });
            },
            // Haalt de grootboeklijst opnieuw uit het pakket op (alleen de cache,
            // nooit de mapping). Bij niet-opgeslagen wijzigingen eerst een confirm,
            // want bij succes herladen we de pagina voor de verse opties.
            refresh: function () {
                if (this.dirty &&
                    !confirm(gettext('Niet-opgeslagen wijzigingen gaan verloren bij verversen. Doorgaan?'))) {
                    return;
                }
                var self = this;
                self.refreshing = true;
                fetch(self.$root.dataset.refreshUrl, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.success) {
                        showToast('success', gettext('Grootboeklijst vernieuwd'));
                        window.location.reload();
                    } else {
                        showToast('error', data.error || gettext('Vernieuwen mislukt'));
                        self.refreshing = false;
                    }
                })
                .catch(function () {
                    showToast('error', gettext('Vernieuwen mislukt'));
                    self.refreshing = false;
                });
            }
        };
    });
});

document.addEventListener('alpine:init', function () {
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    // Rekeningenlijst voor de bitcoin-tegenrekening ophalen of verversen. Een
    // koppeling van vóór deze feature heeft de lijst nog niet, en zou anders een
    // lege keuzelijst tonen zonder manier om hem te vullen.
    Alpine.data('bitcoinAccountCard', function () {
        return {
            refreshing: false,
            refresh: function () {
                var self = this;
                self.refreshing = true;
                fetch(self.$root.dataset.refreshUrl, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.success) {
                        showToast('success', gettext('%(aantal)s rekening(en) opgehaald').replace('%(aantal)s', data.count));
                        window.location.reload();
                    } else {
                        showToast('error', data.error || gettext('Ophalen mislukt'));
                        self.refreshing = false;
                    }
                })
                .catch(function () {
                    showToast('error', gettext('Ophalen mislukt'));
                    self.refreshing = false;
                });
            }
        };
    });
});
