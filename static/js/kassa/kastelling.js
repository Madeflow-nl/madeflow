/* Kassatelling: het meelopende totaal en de vergelijking, in de browser.
 *
 * Vooruitrekenen voor de ogen van de teller, meer niet. De service rekent bij
 * het opslaan opnieuw en die uitkomst is de waarheid; wat hier staat mag dus
 * nooit ergens anders in terechtkomen dan op het scherm.
 *
 * Alles in hele centen als integer, precies zoals het model de coupures bewaart.
 * Het oude Electron-appje rekende in floats en daar sloop afronding in.
 *
 * Werkt in beide schillen: het script kent geen CSS-classes, alleen de
 * data-attributen (data-centen, data-step, data-totaal en de rest). De kassa-iPad
 * en de backoffice hebben dus dezelfde rekenmachine onder een andere jas.
 *
 * Vanilla, geen framework: de pagina hoort ook zonder JavaScript te werken (de
 * number-velden zijn dan gewoon typbaar) en de zusterpagina dagafsluiten.html
 * doet het net zo. Doel is Safari 14 op de iPad, dus ES5-achtig en geen
 * moderne Web API's.
 */
(function () {
    "use strict";

    /* Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het
       Nederlands. Hele zinnen met %(naam)s, het bedrag is dan al opgemaakt. */
    var gettext =
        window.django && typeof django.gettext === "function"
            ? django.gettext
            : function (s) {
                  return s;
              };
    function zin(fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) {
            return waarden[k];
        });
    }

    var form = document.getElementById("kt-form");
    if (!form) return;

    var uitkomst = document.getElementById("kt-uitkomst");
    var velden = form.querySelectorAll("[data-centen]");
    var startCenten = naarCenten(form.getAttribute("data-startbedrag"));
    var kasgeldCenten = naarCenten(form.getAttribute("data-kasgeld"));
    var meldgrensCenten = naarCenten(form.getAttribute("data-meldgrens"));

    /* "134,80" of "134.80" naar 13480. Nooit via parseFloat op het eindbedrag:
       dat is precies waar de afronding misging. */
    function naarCenten(tekst) {
        if (!tekst) return 0;
        var schoon = String(tekst).replace(",", ".").trim();
        var getal = parseFloat(schoon);
        if (isNaN(getal)) return 0;
        return Math.round(getal * 100);
    }

    function alsEuro(centen) {
        var teken = centen < 0 ? "-" : "";
        var absoluut = Math.abs(centen);
        var heel = Math.floor(absoluut / 100);
        var rest = absoluut % 100;
        return "€ " + teken + heel + "," + (rest < 10 ? "0" : "") + rest;
    }

    function aantalVan(veld) {
        var waarde = parseInt(veld.value, 10);
        if (isNaN(waarde) || waarde < 0) return 0;
        return waarde;
    }

    function zet(selector, tekst) {
        var el = form.querySelector(selector);
        if (el) el.textContent = tekst;
    }

    /* Verbergen doet twee dingen: het hidden-attribuut voor schermlezers, en
       display voor het oog. Alleen het attribuut is niet genoeg: een class als
       .btn zet display:inline-flex en wint van de browser-regel achter [hidden],
       zodat een "verborgen" knop gewoon zichtbaar blijft staan. */
    function toon(el, zichtbaar) {
        if (!el) return;
        el.hidden = !zichtbaar;
        el.style.display = zichtbaar ? "" : "none";
    }

    function herbereken() {
        var totaal = 0;
        var perGroep = {};
        for (var i = 0; i < velden.length; i++) {
            var veld = velden[i];
            var centen = parseInt(veld.getAttribute("data-centen"), 10) * aantalVan(veld);
            totaal += centen;
            var groep = veld.getAttribute("data-groep");
            perGroep[groep] = (perGroep[groep] || 0) + centen;
            /* Binnen de eigen rij zoeken: in de backoffice staan meerdere velden
               naast elkaar in dezelfde rij, en dan zou een zoektocht vanaf de
               grootouder het bedrag van de buurman overschrijven. */
            var rij = veld.closest("[data-rij]") || veld.parentNode.parentNode;
            var bedrag = rij ? rij.querySelector("[data-regelbedrag]") : null;
            if (bedrag) bedrag.textContent = alsEuro(centen);
        }
        for (var slug in perGroep) {
            if (Object.prototype.hasOwnProperty.call(perGroep, slug)) {
                zet('[data-subtotaal="' + slug + '"]', alsEuro(perGroep[slug]));
            }
        }
        zet("[data-totaal]", alsEuro(totaal));
        werkUitkomstBij(totaal);
    }

    function werkUitkomstBij(totaal) {
        var start = eigenStartbedrag();
        var verwacht = start + kasgeldCenten;
        var verschil = totaal - verwacht;
        var afdracht = naarCenten(afdrachtVeld() ? afdrachtVeld().value : "");

        zet("[data-staffel-start]", alsEuro(start));
        zet("[data-staffel-verwacht]", alsEuro(verwacht));
        zet("[data-staffel-geteld]", alsEuro(totaal));
        zet("[data-verschil]", alsEuro(verschil));
        zet("[data-restbedrag]", alsEuro(totaal - afdracht));

        var bovenGrens = Math.abs(verschil) > meldgrensCenten;
        var blok = form.querySelector("[data-verschil-blok]");
        if (blok) {
            if (bovenGrens) blok.className = "kt-verschil is-boven-grens";
            else blok.className = "kt-verschil";
        }
        var uitleg;
        if (verschil === 0) {
            uitleg = gettext("Klopt precies met de kassa.");
        } else if (bovenGrens) {
            uitleg = zin(
                verschil < 0
                    ? gettext("Er ligt %(bedrag)s minder in de kassalade dan verwacht. Geef een reden op.")
                    : gettext("Er ligt %(bedrag)s meer in de kassalade dan verwacht. Geef een reden op."),
                { bedrag: alsEuro(Math.abs(verschil)) }
            );
        } else {
            uitleg = gettext("Klopt met de kassa.");
        }
        zet("[data-verschil-uitleg]", uitleg);
        toon(form.querySelector("[data-reden-verplicht]"), bovenGrens);
    }

    /* Bij een eerste telling typt de gebruiker het startbedrag zelf; daarna komt
       het uit de ketting en staat het als data-attribuut op de form. */
    function eigenStartbedrag() {
        var veld = form.querySelector('input[name="startbedrag"]');
        return veld ? naarCenten(veld.value) : startCenten;
    }

    function afdrachtVeld() {
        return form.querySelector('input[name="bankafdracht"]');
    }

    var knoppen = form.querySelectorAll("[data-step]");
    for (var k = 0; k < knoppen.length; k++) {
        (function (knop) {
            knop.addEventListener("click", function () {
                var invoer = knop.parentNode.querySelector("[data-centen]");
                if (!invoer) return;
                var nieuw = aantalVan(invoer) + parseInt(knop.getAttribute("data-step"), 10);
                invoer.value = nieuw < 0 ? 0 : nieuw;
                herbereken();
            });
        })(knoppen[k]);
    }

    /* Tik je op een veld met 0, dan gaat de 0 weg: anders typ je "05" of moet je
       eerst wissen. Laat je het veld leeg achter, dan komt de 0 terug, zodat er
       nooit een leeg vakje tussen de getelde coupures staat. */
    function leegBijFocus() {
        if (this.value === "0") this.value = "";
    }
    function nulBijBlur() {
        if (this.value === "") {
            this.value = "0";
            herbereken();
        }
    }
    for (var v = 0; v < velden.length; v++) {
        velden[v].addEventListener("input", herbereken);
        velden[v].addEventListener("focus", leegBijFocus);
        velden[v].addEventListener("blur", nulBijBlur);
    }
    var startVeld = form.querySelector('input[name="startbedrag"]');
    if (startVeld) startVeld.addEventListener("input", herbereken);
    if (afdrachtVeld()) afdrachtVeld().addEventListener("input", herbereken);

    /* Het inklappen gebeurt hier en niet in de template: zonder JavaScript zou de
       knop "Klaar met tellen" niets doen en zat de opslaan-knop in een blok dat
       nooit meer opengaat. Dus staat alles open in de HTML, en klapt dit script het
       dicht zodra het draait (behalve als er een formulierfout te lezen valt). */
    var toonKnop = form.querySelector("[data-toon-uitkomst]");
    if (toonKnop && uitkomst && !form.querySelector("[data-veldfout]")) {
        toon(toonKnop, true);
        toon(uitkomst, false);
        toonKnop.addEventListener("click", function () {
            toon(uitkomst, true);
            toon(toonKnop, false);
            herbereken();
            uitkomst.scrollIntoView();
        });
    }

    herbereken();
})();
