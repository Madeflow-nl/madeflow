/**
 * Kassamelding voor reserveer direct (keuzes van de productowner 15 nov 2026: 3a en 1a).
 *
 * Elke 15 seconden de ongeziene meldingen ophalen. Een betaalde reservering
 * verschijnt over het hele scherm ('Leg apart voor <naam>'), met een toon die
 * elke 10 seconden terugkomt tot iemand 'Gezien, ligt apart' tikt. 'Betaald
 * maar op' toont de terugstorting met 'Gezien'. Meerdere: op volgorde, met
 * teller. Escape sluit niet: actief wegklikken.
 *
 * Geluid: browsers spelen pas af na een eerste tik op de pagina; na die tik
 * maakt de kassa de toon klaar, buiten het tikpad (in rustige tijd). Geen audiobestand, de toon komt uit WebAudio.
 * Alles via createElement en textContent: een klantnaam telt nooit als opmaak.
 */
(function () {
    'use strict';

    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    // Bedragen en tijden zijn dan al opgemaakt; klantnaam en productnamen komen ongewijzigd binnen.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    function zin(fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    }

    var POLL_MS = 15000;
    var TOON_MS = 10000;

    var wortel = document.getElementById('reservering-melding');
    if (!wortel || !window.fetch) return;

    var rij = []; // meldingen die nog weggeklikt moeten
    var toonTimer = null;
    var audio = null;
    var bezig = false;

    function maak(tag, klasse, inhoud) {
        var el = document.createElement(tag);
        if (klasse) el.className = klasse;
        if (inhoud !== undefined && inhoud !== null) el.textContent = inhoud;
        return el;
    }

    function csrf() {
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function ontgrendel() {
        if (audio) return;
        var Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        try {
            audio = new Ctx();
        } catch (e) {
            audio = null;
        }
    }
    // Pas ná de tik, in de taak na het eerstvolgende frame: synchroon in pointerdown kostte de eerste
    // tik na het openen ~100 ms voordat het product op de bon stond (PLAN_KASSA_HANDHELD COMMIT_10a).
    // Na een tik heeft de pagina al gebruikersactivatie, dus de toon mag daarna gewoon klinken.
    var gepland = false;
    function planOntgrendel() {
        if (audio || gepland) return;
        gepland = true;
        requestAnimationFrame(function () {
            setTimeout(function () { gepland = false; ontgrendel(); }, 0);
        });
    }
    document.addEventListener('pointerup', planOntgrendel, { passive: true });

    function toon() {
        if (!audio) return;
        try {
            if (audio.state === 'suspended') audio.resume();
            [0, 0.22].forEach(function (start, i) {
                var osc = audio.createOscillator();
                var vol = audio.createGain();
                osc.type = 'sine';
                osc.frequency.value = i ? 1046 : 784;
                vol.gain.setValueAtTime(0.0001, audio.currentTime + start);
                vol.gain.exponentialRampToValueAtTime(0.4, audio.currentTime + start + 0.02);
                vol.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + start + 0.2);
                osc.connect(vol);
                vol.connect(audio.destination);
                osc.start(audio.currentTime + start);
                osc.stop(audio.currentTime + start + 0.22);
            });
        } catch (e) {
            /* geen geluid: het venster blijft gewoon staan */
        }
    }

    function euro(bedrag) {
        return '€ ' + Number(bedrag).toFixed(2).replace('.', ',');
    }

    function sluit() {
        clearInterval(toonTimer);
        toonTimer = null;
        while (wortel.firstChild) wortel.removeChild(wortel.firstChild);
        wortel.hidden = true;
    }

    function gezien(melding, knop) {
        knop.disabled = true;
        window
            .fetch(wortel.getAttribute('data-gezien-url'), {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                body: JSON.stringify({ reservering_id: melding.id }),
            })
            .then(function (antwoord) {
                if (!antwoord.ok && antwoord.status !== 404) throw new Error('HTTP ' + antwoord.status);
                rij = rij.filter(function (m) { return m.id !== melding.id; });
                toonEerste();
            })
            .catch(function () {
                knop.disabled = false; // opnieuw proberen kan
            });
    }

    function toonEerste() {
        if (!rij.length) {
            sluit();
            return;
        }
        var melding = rij[0];
        var betaald = melding.soort === 'betaald';
        while (wortel.firstChild) wortel.removeChild(wortel.firstChild);

        var kaart = maak('div', 'rm-kaart' + (betaald ? '' : ' rm-kaart--op'));
        kaart.setAttribute('role', 'alertdialog');
        kaart.setAttribute('aria-modal', 'true');
        kaart.setAttribute('aria-labelledby', 'rm-titel');
        var kop = maak('p', 'rm-label', betaald ? gettext('ONLINE RESERVERING · BETAALD') : gettext('BETAALD MAAR OP · GELD TERUG'));
        if (rij.length > 1) kop.textContent += ' · ' + zin(gettext('1 van %(aantal)s'), { aantal: rij.length });
        kaart.appendChild(kop);
        var titel = maak('h2', 'rm-titel', betaald ? zin(gettext('Leg apart voor %(naam)s'), { naam: melding.naam }) : melding.naam);
        titel.id = 'rm-titel';
        kaart.appendChild(titel);
        var regels = maak('div', 'rm-regels');
        melding.regels.forEach(function (regel) {
            regels.appendChild(maak('p', 'rm-regel', regel.aantal + ' × ' + regel.naam));
        });
        kaart.appendChild(regels);
        var info = betaald
            ? [melding.telefoon, melding.ophalen_voor ? zin(gettext('haalt vandaag vóór %(tijd)s'), { tijd: melding.ophalen_voor }) : '',
               zin(gettext('%(bedrag)s betaald'), { bedrag: euro(melding.bedrag) })].filter(Boolean).join(' · ')
            : zin(gettext('Het brood was al weg. %(bedrag)s gaat automatisch terug; de klant krijgt een mail.'), { bedrag: euro(melding.bedrag) });
        kaart.appendChild(maak('p', 'rm-info', info));
        var knop = maak('button', 'rm-knop', betaald ? gettext('Gezien, ligt apart') : gettext('Gezien'));
        knop.type = 'button';
        knop.addEventListener('click', function () { gezien(melding, knop); });
        kaart.appendChild(knop);

        wortel.appendChild(kaart);
        wortel.hidden = false;
        knop.focus();
        clearInterval(toonTimer);
        toon();
        toonTimer = setInterval(toon, TOON_MS);
    }

    function haalOp() {
        if (bezig) return;
        bezig = true;
        window
            .fetch(wortel.getAttribute('data-url'), {
                credentials: 'same-origin',
                headers: { Accept: 'application/json' },
            })
            .then(function (antwoord) {
                if (!antwoord.ok) throw new Error('HTTP ' + antwoord.status);
                return antwoord.json();
            })
            .then(function (data) {
                var bekend = {};
                rij.forEach(function (m) { bekend[m.id] = true; });
                var nieuw = (data.meldingen || []).filter(function (m) { return !bekend[m.id]; });
                var wasLeeg = !rij.length;
                rij = rij.concat(nieuw);
                if (wasLeeg && rij.length) toonEerste();
                else if (nieuw.length && rij.length > 1) toonEerste(); // teller bijwerken
            })
            .catch(function () {
                /* stil: de volgende poll probeert het opnieuw */
            })
            .then(function () {
                bezig = false;
            });
    }

    haalOp();
    setInterval(haalOp, POLL_MS);
})();
