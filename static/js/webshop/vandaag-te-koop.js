/**
 * Vandaag nog te koop in de bakkerij (winkelpot).
 *
 * Leest de openbare stand (data-url op #vandaag-te-koop) en toont, alleen als
 * de bakkerij open is en er iets vrij ligt, een zwevende knop en een venster
 * met fototegels. Het venster opent vanzelf één keer per bezoek (sessionStorage:
 * doorklikken en verversen openen het niet opnieuw, een nieuw bezoek wel);
 * daarna blijft de knop. Geen stand, een fout of een stand ouder dan een
 * kwartier: er verschijnt niets.
 *
 * Reserveer direct: geeft de stand een ``reserveer_url``, dan krijgt elke tegel
 * de prijs en een '+ Kies' met aantal (hooguit wat er vrij ligt), en onder de
 * tegels de knop 'Reserveer direct' naar de reserveerpagina op de bestelsite met
 * de keuze in de link (``?keuze=<id>:<aantal>,...``). De server toetst alles opnieuw.
 * Daaronder 'Ik wil voor een andere dag bestellen' naar de webshop.
 *
 * Draait op klanttelefoons (Safari 14): geen optional chaining, alles via
 * createElement en textContent, zodat een productnaam nooit als opmaak telt.
 */
(function () {
    'use strict';

    var VERVERS_MS = 60000;
    var MAX_OUD_MS = 15 * 60 * 1000;
    var GEZIEN = 'vandaag-te-koop-gezien';

    var wortel = document.getElementById('vandaag-te-koop');
    if (!wortel || !window.fetch) return;
    var tekst = wortel.dataset;
    var knop = null;
    var venster = null;
    var waas = null;
    var timer = null;
    var stand = null;
    var gekozen = {}; // product-id -> aantal (reserveer direct)

    function maak(tag, klasse, inhoud) {
        var el = document.createElement(tag);
        if (klasse) el.className = klasse;
        if (inhoud !== undefined && inhoud !== null) el.textContent = inhoud;
        return el;
    }

    function centen(prijs) {
        var waarde = parseFloat(prijs);
        return isNaN(waarde) ? null : Math.round(waarde * 100);
    }

    function euro(bedrag) {
        return '€ ' + (bedrag / 100).toFixed(2).replace('.', ',');
    }

    function kanReserveren(brood) {
        return !!(stand && stand.reserveer_url && brood.id && centen(brood.prijs) !== null);
    }

    function kies(brood, verschil) {
        var aantal = (gekozen[brood.id] || 0) + verschil;
        if (aantal > brood.vrij) aantal = brood.vrij;
        if (aantal <= 0) delete gekozen[brood.id];
        else gekozen[brood.id] = aantal;
        vulVenster(brood.id + (verschil > 0 ? '-meer' : '-minder'));
    }

    function knopje(klasse, inhoud, label, focus, actie) {
        var b = maak('button', klasse, inhoud);
        b.type = 'button';
        if (label) b.setAttribute('aria-label', label);
        b.setAttribute('data-vtk-focus', focus);
        b.addEventListener('click', actie);
        return b;
    }

    function keuzeVan(brood) {
        var aantal = gekozen[brood.id] || 0;
        if (!aantal) {
            return knopje('vtk-kies', tekst.kies, brood.naam + ': ' + tekst.kies, brood.id + '-meer',
                function () { kies(brood, 1); });
        }
        var stapper = maak('div', 'vtk-stapper');
        stapper.appendChild(knopje('vtk-stap', '−', tekst.minder + ' ' + brood.naam,
            brood.id + '-minder', function () { kies(brood, -1); }));
        stapper.appendChild(maak('span', 'vtk-gekozen', String(aantal)));
        var meer = knopje('vtk-stap', '+', tekst.meer + ' ' + brood.naam, brood.id + '-meer',
            function () { kies(brood, 1); });
        meer.disabled = aantal >= brood.vrij;
        stapper.appendChild(meer);
        return stapper;
    }

    function reserveerKnop() {
        var keuze = [];
        var stuks = 0;
        var totaal = 0;
        stand.broden.forEach(function (brood) {
            var aantal = gekozen[brood.id];
            if (!aantal) return;
            keuze.push(brood.id + ':' + aantal);
            stuks += aantal;
            totaal += aantal * centen(brood.prijs);
        });
        if (!keuze.length) return null;
        var a = maak('a', 'vtk-reserveer',
            tekst.reserveer + ' · ' + stuks + ' ' + (stuks === 1 ? tekst.brood : tekst.broden) +
            ' · ' + euro(totaal));
        a.href = stand.reserveer_url + '?keuze=' + keuze.join(',');
        return a;
    }

    function bijGekozenStand() {
        var nieuw = {};
        stand.broden.forEach(function (brood) {
            var aantal = gekozen[brood.id];
            if (aantal && kanReserveren(brood)) nieuw[brood.id] = Math.min(aantal, brood.vrij);
        });
        gekozen = nieuw;
    }

    function alGezien() {
        try {
            return window.sessionStorage.getItem(GEZIEN) === '1';
        } catch (e) {
            return false;
        }
    }

    function onthoudGezien() {
        try {
            window.sessionStorage.setItem(GEZIEN, '1');
        } catch (e) {
            /* geen opslag: het venster opent dan bij elke pagina, dat is acceptabel */
        }
    }

    function bruikbaar(data) {
        if (!data || data.zichtbaar !== true || !data.broden || !data.broden.length) return false;
        var bijgewerkt = Date.parse(data.bijgewerkt);
        return !isNaN(bijgewerkt) && Date.now() - bijgewerkt <= MAX_OUD_MS;
    }

    function haalOp() {
        return window
            .fetch(tekst.url, { headers: { Accept: 'application/json' }, credentials: 'omit' })
            .then(function (antwoord) {
                if (!antwoord.ok) throw new Error('HTTP ' + antwoord.status);
                return antwoord.json();
            });
    }

    function tegel(brood) {
        var el = maak('div', 'vtk-tegel');
        var foto;
        if (brood.foto) {
            foto = maak('img', 'vtk-foto');
            foto.src = brood.foto;
            foto.alt = '';
            foto.loading = 'lazy';
        } else {
            foto = maak('div', 'vtk-foto');
        }
        el.appendChild(foto);
        var laag = brood.vrij <= 2;
        el.appendChild(
            maak(
                'span',
                'vtk-aantal' + (laag ? ' vtk-aantal--laag' : ''),
                laag ? tekst.nog + ' ' + brood.vrij : String(brood.vrij)
            )
        );
        el.appendChild(maak('p', 'vtk-naam', brood.naam));
        if (centen(brood.prijs) !== null) el.appendChild(maak('p', 'vtk-prijs', euro(centen(brood.prijs))));
        if (kanReserveren(brood)) {
            el.appendChild(keuzeVan(brood));
            if (gekozen[brood.id]) el.className += ' vtk-tegel--gekozen';
        }
        return el;
    }

    function actie(klasse, label, href, nieuwTabblad) {
        var a = maak('a', 'vtk-actie' + (klasse ? ' ' + klasse : ''), label);
        a.href = href;
        if (nieuwTabblad) {
            a.target = '_blank';
            a.rel = 'noopener';
        }
        return a;
    }

    function vulVenster(focus) {
        while (venster.firstChild) venster.removeChild(venster.firstChild);
        bijGekozenStand();

        var kop = maak('div', 'vtk-kop');
        var links = maak('div');
        var titel = maak('h2', 'vtk-titel', tekst.titel);
        titel.id = 'vtk-titel';
        links.appendChild(titel);
        var sub = maak('p', 'vtk-sub');
        var stip = maak('span', 'vtk-stip');
        stip.setAttribute('aria-hidden', 'true');
        sub.appendChild(stip);
        sub.appendChild(
            document.createTextNode(
                (stand.reserveer_url ? '' : tekst.uitleg + ' · ') +
                    tekst.openTot + ' ' + stand.sluit_om +
                    ' · ' + tekst.bijgewerkt + ' ' + stand.bijgewerkt.slice(11, 16)
            )
        );
        links.appendChild(sub);
        kop.appendChild(links);
        var sluit = maak('button', 'vtk-sluit', '×');
        sluit.type = 'button';
        sluit.setAttribute('aria-label', tekst.sluiten);
        sluit.addEventListener('click', dicht);
        kop.appendChild(sluit);
        venster.appendChild(kop);

        var tegels = maak('div', 'vtk-tegels' + (stand.reserveer_url ? ' vtk-tegels--reserveren' : ''));
        stand.broden.forEach(function (brood) {
            tegels.appendChild(tegel(brood));
        });
        venster.appendChild(tegels);

        var reserveer = stand.reserveer_url ? reserveerKnop() : null;
        if (reserveer) venster.appendChild(reserveer);
        if (stand.reserveer_url && stand.bestel_url) {
            // Wie vandaag niet kan, bestelt voor een andere dag in de webshop.
            var andereDag = maak('a', 'vtk-andere-dag', tekst.andereDag);
            andereDag.href = stand.bestel_url;
            venster.appendChild(andereDag);
        }

        var acties = maak('div', 'vtk-acties');
        if (stand.whatsapp) {
            acties.appendChild(
                actie('vtk-actie--whatsapp', tekst.whatsapp, 'https://wa.me/' + stand.whatsapp, true)
            );
        }
        if (stand.telefoon) {
            acties.appendChild(
                actie('', tekst.bel, 'tel:' + stand.telefoon.replace(/[^0-9+]/g, ''), false)
            );
        }
        if (acties.childNodes.length === 1) acties.className += ' vtk-acties--een';
        if (acties.childNodes.length) venster.appendChild(acties);

        if (stand.bestel_url && !stand.reserveer_url) {
            var bestel = maak(
                'a',
                'vtk-bestel',
                stand.bestel_dag ? tekst.bestel + ' ' + stand.bestel_dag : tekst.bestelVooruit
            );
            bestel.href = stand.bestel_url;
            venster.appendChild(bestel);
        }
        if (focus) {
            var terug = venster.querySelector('[data-vtk-focus="' + focus + '"]:not([disabled])') ||
                venster.querySelector('[data-vtk-focus^="' + String(focus).split('-')[0] + '-"]');
            if (terug) terug.focus();
        }
    }

    function open() {
        if (!stand) return;
        vulVenster();
        waas.hidden = false;
        venster.hidden = false;
        knop.setAttribute('aria-expanded', 'true');
        venster.focus();
        clearInterval(timer);
        timer = setInterval(ververs, VERVERS_MS);
    }

    function dicht() {
        if (!venster || venster.hidden) return;
        waas.hidden = true;
        venster.hidden = true;
        knop.setAttribute('aria-expanded', 'false');
        clearInterval(timer);
        knop.focus();
    }

    function weg() {
        clearInterval(timer);
        stand = null;
        wortel.hidden = true;
    }

    function ververs() {
        haalOp()
            .then(function (data) {
                if (!bruikbaar(data)) {
                    weg();
                    return;
                }
                stand = data;
                if (!venster.hidden) vulVenster();
            })
            .catch(weg);
    }

    function bouw() {
        knop = maak('button', 'vtk-knop');
        knop.type = 'button';
        knop.setAttribute('aria-expanded', 'false');
        knop.setAttribute('aria-controls', 'vtk-venster');
        knop.appendChild(maak('span', 'vtk-stip'));
        knop.appendChild(maak('span', '', tekst.knop));
        knop.addEventListener('click', open);

        waas = maak('div', 'vtk-waas');
        waas.hidden = true;
        waas.addEventListener('click', dicht);

        venster = maak('div', 'vtk-venster');
        venster.id = 'vtk-venster';
        venster.hidden = true;
        venster.setAttribute('role', 'dialog');
        venster.tabIndex = -1; // focus bij openen, zonder kader om het kruisje
        venster.setAttribute('aria-labelledby', 'vtk-titel');

        document.addEventListener('keydown', function (gebeurtenis) {
            if (gebeurtenis.key === 'Escape') dicht();
        });

        if (document.querySelector('.whatsapp-fab')) wortel.className += ' vtk--boven-whatsapp';
        wortel.appendChild(knop);
        wortel.appendChild(waas);
        wortel.appendChild(venster);
        wortel.hidden = false;
    }

    haalOp()
        .then(function (data) {
            if (!bruikbaar(data)) return;
            stand = data;
            bouw();
            if (!alGezien()) {
                onthoudGezien();
                open();
            }
        })
        .catch(function () {
            /* geen stand: de site werkt gewoon door zonder knop */
        });
})();
