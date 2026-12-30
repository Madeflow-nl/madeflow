/**
 * Nieuwe-klant-pagina: "Bedoel je deze klant?" bij een e-mailadres dat al
 * bij een klant hoort. Twee bronnen, één weergave:
 * - server: na een geweigerde POST staat de bestaande klant in json_script
 *   (#bestaande-klant), zodat de suggestie direct naast de melding staat;
 * - live: tijdens het typen zoekt hij via de klant-zoek-API (prefix op e-mail,
 *   vanaf 3 tekens, max 5), net als bij een nieuwe bestelling.
 * De server-voordeur (CustomerCreateForm.clean_email) blijft de echte grens.
 */
document.addEventListener('alpine:init', function () {
    Alpine.data('dubbeleKlant', function () {
        return {
            matches: [],

            init: function () {
                var node = document.getElementById('bestaande-klant');
                if (!node) return;
                try {
                    var klant = JSON.parse(node.textContent);
                    if (klant && klant.id) this.matches = [klant];
                } catch (e) {
                    this.matches = [];
                }
            },

            check: function (raw) {
                var self = this;
                var query = (raw || '').trim();
                var needle = query.toLowerCase();
                if (needle.length < 3) {
                    this.matches = [];
                    return;
                }
                fetch('/customers/api/search/?q=' + encodeURIComponent(query), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) { return r.ok ? r.json() : { results: [] }; })
                    .then(function (data) {
                        self.matches = (data.results || []).filter(function (c) {
                            return (c.email || '').toLowerCase().indexOf(needle) === 0;
                        }).slice(0, 5);
                    })
                    .catch(function () {
                        // Stil: de server-voordeur vangt de dubbele e-mail alsnog af.
                        self.matches = [];
                    });
            },

            detailUrl: function (klant) {
                return '/customers/' + encodeURIComponent(klant.id) + '/';
            }
        };
    });
});
