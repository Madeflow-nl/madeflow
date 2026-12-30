/**
 * Reserveer direct, terugkeerpagina: zolang de uitkomst nog 'wachten' is, elke
 * twee seconden de status opvragen (alleen het uitkomstwoord, geen gegevens) en
 * de pagina opnieuw laden zodra hij bekend is. Na twee minuten stoppen: dan
 * staat de uitleg er nog en kan de klant zelf verversen.
 *
 * Op de reserveerpagina: de knop 'Betaal direct' gaat uit zodra het formulier
 * verstuurd wordt, zodat een tweede tik geen tweede poging start.
 *
 * Safari 14: geen optional chaining.
 */
(function () {
    'use strict';

    var formulier = document.getElementById('rsv-form');
    if (formulier) {
        formulier.addEventListener('submit', function () {
            var knop = formulier.querySelector('button[type="submit"]');
            if (knop) knop.disabled = true;
        });
    }

    var wortel = document.getElementById('rsv-terug');
    if (!wortel || !window.fetch || wortel.getAttribute('data-uitkomst') !== 'wachten') return;
    var url = wortel.getAttribute('data-status-url');
    var pogingen = 0;

    function kijk() {
        pogingen += 1;
        window
            .fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
            .then(function (antwoord) {
                return antwoord.ok ? antwoord.json() : null;
            })
            .then(function (data) {
                if (data && data.uitkomst && data.uitkomst !== 'wachten') {
                    window.location.reload();
                } else if (pogingen < 60) {
                    setTimeout(kijk, 2000);
                }
            })
            .catch(function () {
                if (pogingen < 60) setTimeout(kijk, 2000);
            });
    }

    setTimeout(kijk, 2000);
})();
