/**
 * Modal "Nieuw ingrediënt" (en "Allergenen aanvullen") voor het receptscherm en de ingrediëntenpagina.
 *
 * Gedeeld klassiek script (geen module): window.NieuwIngredientModal.open(opties) geeft een belofte
 * met het aangemaakte of bijgewerkte ingrediënt (de JSON van de API), of null bij Annuleren.
 *
 * opties: { naam, voorstel? }          nieuw ingrediënt; het voorstel komt anders van de server
 *         { ingredient, modus:'aanvullen' }  bestaand ingrediënt: soort, allergenen en prijs bevestigen
 *
 * De stappen volgen de mockup van 6 dec 2026: bedoel-je (alleen bij vrijwel gelijke naam), soort met
 * rekenuitleg, allergenen eenmaal bevestigen (of "bevat geen allergenen"), voeding uit een exacte
 * NEVO-treffer of "Vul ik later aan", prijs per kg optioneel. Alle tekst gaat via textContent.
 *
 * Safari 14+ compatible.
 */
(function () {
    'use strict';

    var gettext = window.django && typeof window.django.gettext === 'function'
        ? window.django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    var VOORSTEL_URL = '/recipes/api/ingredients/voorstel/?name=';
    var CREATE_URL = '/recipes/api/ingredients/create/';
    var UPDATE_URL = '/recipes/api/ingredients/';  // + id + /update/

    function csrf() {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? m[1] : '';
    }

    function vraag(url, body) {
        var opties = { headers: { 'X-CSRFToken': csrf() } };
        if (body) {
            opties.method = 'POST';
            opties.headers['Content-Type'] = 'application/json';
            opties.body = JSON.stringify(body);
        }
        return fetch(url, opties).then(function (resp) {
            return resp.json().catch(function () { return {}; }).then(function (data) {
                return { ok: resp.ok, data: data };
            });
        });
    }

    function el(tag, eigenschappen, kinderen) {
        var node = document.createElement(tag);
        var props = eigenschappen || {};
        Object.keys(props).forEach(function (k) {
            if (k === 'class') node.className = props[k];
            else if (k === 'text') node.textContent = props[k];
            else if (k.indexOf('on') === 0) node.addEventListener(k.slice(2), props[k]);
            else node.setAttribute(k, props[k]);
        });
        (kinderen || []).forEach(function (kind) { if (kind) node.appendChild(kind); });
        return node;
    }

    /** Prijs per kg uit tekst ("4,50" of "4.50"); null = leeg, NaN = ongeldig. */
    function leesPrijs(tekst) {
        var t = (tekst || '').trim().replace(',', '.');
        if (!t) return null;
        if (!/^\d{1,5}(\.\d{1,2})?$/.test(t)) return NaN;
        return t;
    }

    function soortUitleg(soort) {
        if (soort === 'bloem') return gettext('Telt mee als meel in het bakkerspercentage.');
        if (soort === 'vloeistof') return gettext('Telt mee als water voor de hydratatie.');
        return gettext('Telt niet mee als meel of water.');
    }

    function open(opties) {
        return new Promise(function (resolve) {
            var aanvullen = opties.modus === 'aanvullen' && opties.ingredient;
            // Al bevestigd (Aanvullen van een bevestigd ingrediënt): de vragen staan beantwoord en
            // het scherm zegt niet dat er iets open blijft.
            var alBevestigd = !!aanvullen && opties.ingredient.allergens_unconfirmed === false;
            var vorigeFocus = document.activeElement;
            var overlay = el('div', { 'class': 'bo-modal-overlay nim-overlay' });
            document.body.appendChild(overlay);

            var st = {
                voorstel: null, fase: 'laden', soort: 'overig', al: {}, ans: {}, geen: false, conf: false,
                nevo: 'auto', prijs: '', extra: false, fout: '', bezig: false,
            };

            function sluit(resultaat) {
                document.removeEventListener('keydown', toets, true);
                if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
                if (vorigeFocus && vorigeFocus.focus) vorigeFocus.focus();
                resolve(resultaat);
            }

            function toets(e) {
                if (e.key === 'Escape') { e.stopPropagation(); sluit(null); return; }
                if (e.key !== 'Tab') return;
                var focusbaar = overlay.querySelectorAll('button:not([disabled]), input:not([disabled])');
                if (!focusbaar.length) return;
                var eerste = focusbaar[0];
                var laatste = focusbaar[focusbaar.length - 1];
                if (e.shiftKey && document.activeElement === eerste) { e.preventDefault(); laatste.focus(); }
                else if (!e.shiftKey && document.activeElement === laatste) { e.preventDefault(); eerste.focus(); }
            }
            document.addEventListener('keydown', toets, true);

            function chip(tekst, aan, klik, rol) {
                var b = el('button', {
                    type: 'button', 'class': 'nim-chip pf-allergen-pill', text: tekst,
                    'aria-pressed': rol === 'radio' ? null : String(aan),
                    onclick: klik,
                });
                if (rol === 'radio') { b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(aan)); }
                if (aan) { b.classList.add('is-aan'); b.classList.add('is-selected'); }
                return b;
            }

            function sectieKop(titel, notitie, soort) {
                var kop = el('div', { 'class': 'nim-kop', text: titel });
                if (notitie) kop.appendChild(el('span', { 'class': 'nim-kop__note nim-kop__note--' + soort, text: notitie }));
                return kop;
            }

            function kaartBlokken() {
                var v = st.voorstel;
                var blokken = [];

                // Soort
                var soortRij = el('div', { 'class': 'nim-chips pf-allergen-pills pf-allergen-pills--edit pf-day-pills', role: 'radiogroup', 'aria-label': gettext('Soort') });
                v.soorten.forEach(function (s) {
                    soortRij.appendChild(chip(s.label, st.soort === s.code, function () { st.soort = s.code; teken(); }, 'radio'));
                });
                blokken.push(el('div', { 'class': 'nim-sectie' }, [
                    sectieKop(gettext('Soort'), aanvullen ? '' : (v.category_herkend ? gettext('herkend uit de naam') : gettext('niet herkend, kies zelf')), v.category_herkend ? 'ok' : 'let-op'),
                    soortRij,
                    el('p', { 'class': 'nim-uitleg', text: soortUitleg(st.soort) }),
                ]));

                // Allergenen
                var getoond = {};
                Object.keys(st.al).forEach(function (c) { getoond[c] = true; });
                (v.allergens || []).forEach(function (c) { getoond[c] = true; });
                (v.zeker || []).forEach(function (c) { getoond[c] = true; });
                var labels = {};
                v.allergen_opties.forEach(function (o) { labels[o.code] = o.label; });
                var chips = el('div', { 'class': 'nim-chips pf-allergen-pills pf-allergen-pills--edit' });
                var zeker = v.zeker || [];
                Object.keys(getoond).forEach(function (c) {
                    // Zeker in de naam (notenmix -> Noten): blijft aan, niet uit te vinken
                    // (klikproef 9 dec 2026, ronde 4).
                    if (zeker.indexOf(c) >= 0) {
                        st.al[c] = true;
                        var vast = chip(labels[c] || c, true, null);
                        vast.disabled = true;
                        vast.title = gettext('Zit zeker in dit ingrediënt');
                        chips.appendChild(vast);
                        return;
                    }
                    chips.appendChild(chip(labels[c] || c, !!st.al[c], function () {
                        if (st.al[c]) delete st.al[c]; else st.al[c] = true;
                        st.aangeraakt = true; if (Object.keys(st.al).length) st.geen = false; teken();
                    }));
                });
                chips.appendChild(el('button', { type: 'button', 'class': 'nim-chip nim-chip--extra pf-allergen-pill', text: gettext('+ Ander allergeen'), onclick: function () { st.extra = !st.extra; teken(); } }));
                var allergeenBlok = el('div', { 'class': 'nim-sectie' }, [
                    sectieKop(gettext('Allergenen'), aanvullen ? '' : ((v.allergens || []).length ? gettext('herkend uit de naam') : gettext('niets herkend')), (v.allergens || []).length ? 'ok' : 'let-op'),
                    chips,
                ]);
                if (st.extra) {
                    var rest = el('div', { 'class': 'nim-chips pf-allergen-pills pf-allergen-pills--edit' });
                    v.allergen_opties.filter(function (o) { return !getoond[o.code]; }).forEach(function (o) {
                        rest.appendChild(chip(o.label, false, function () { st.al[o.code] = true; st.aangeraakt = true; st.geen = false; teken(); }));
                    });
                    allergeenBlok.appendChild(rest);
                }
                (v.vragen || []).forEach(function (q) {
                    var rij = el('div', { 'class': 'nim-vraag' }, [el('span', { text: q.vraag })]);
                    var knoppen = el('div', { 'class': 'nim-chips pf-allergen-pills pf-allergen-pills--edit pf-day-pills' });
                    knoppen.appendChild(chip(gettext('Ja'), st.ans[q.code] === 'ja', function () { st.ans[q.code] = 'ja'; st.al[q.code] = true; st.aangeraakt = true; st.geen = false; teken(); }));
                    knoppen.appendChild(chip(gettext('Nee'), st.ans[q.code] === 'nee', function () { st.ans[q.code] = 'nee'; delete st.al[q.code]; st.aangeraakt = true; teken(); }));
                    rij.appendChild(knoppen);
                    allergeenBlok.appendChild(rij);
                });
                var vragenOk = (v.vragen || []).every(function (q) { return st.ans[q.code]; });
                var heeftAl = Object.keys(st.al).length > 0;
                var klaarOmTeBevestigen = vragenOk && (heeftAl || st.geen);
                // Aanklikken is bevestigen (klikronde productowner 8 dec 2026, punt 6): heeft de bakker een
                // allergeen gekozen of een vraag beantwoord, dan geen tweede bevestiging. Alleen een
                // ongemoeid herkend voorstel vraagt nog om "Allergenen kloppen".
                if (st.aangeraakt) st.conf = klaarOmTeBevestigen;
                var actie = el('div', { 'class': 'nim-actie' });
                if (!heeftAl) {
                    var cb = el('input', { type: 'checkbox', id: 'nim-geen' });
                    cb.checked = st.geen;
                    cb.addEventListener('change', function () { st.geen = cb.checked; st.aangeraakt = true; teken(); });
                    actie.appendChild(el('label', { 'class': 'nim-cb', 'for': 'nim-geen' }, [cb, el('span', { text: gettext('Bevat geen allergenen') })]));
                }
                if (!st.geen) {
                    if (st.conf) {
                        actie.appendChild(el('button', { type: 'button', 'class': 'bo-btn bo-btn-secondary bo-btn-sm nim-ok', text: gettext('✓ Allergenen bevestigd'), onclick: function () { st.conf = false; st.aangeraakt = false; teken(); } }));
                    } else {
                        var knop = el('button', { type: 'button', 'class': 'bo-btn bo-btn-primary bo-btn-sm', text: gettext('Allergenen kloppen'), onclick: function () { st.conf = true; teken(); } });
                        if (!klaarOmTeBevestigen) knop.disabled = true;
                        actie.appendChild(knop);
                    }
                }
                allergeenBlok.appendChild(actie);
                blokken.push(allergeenBlok);

                // Voeding (alleen bij een nieuw ingrediënt)
                if (!aanvullen) {
                    var voedingBlok = el('div', { 'class': 'nim-sectie' });
                    if (v.nevo) {
                        voedingBlok.appendChild(sectieKop(gettext('Voeding'), gettext('exacte treffer in NEVO'), 'ok'));
                        var lijst = el('div', { 'class': 'nim-keuzes', role: 'radiogroup', 'aria-label': gettext('Voeding') });
                        [['auto', v.nevo.label || v.name], ['later', gettext('Vul ik later aan')]].forEach(function (o) {
                            var r = el('input', { type: 'radio', name: 'nim-nevo' });
                            r.checked = st.nevo === o[0];
                            r.addEventListener('change', function () { st.nevo = o[0]; teken(); });
                            lijst.appendChild(el('label', { 'class': 'nim-keuze' + (st.nevo === o[0] ? ' is-aan' : '') }, [r, el('span', { text: o[1] })]));
                        });
                        voedingBlok.appendChild(lijst);
                    } else {
                        voedingBlok.appendChild(sectieKop(gettext('Voeding'), gettext('niet gevonden in NEVO'), 'let-op'));
                    }
                    if (!v.nevo || st.nevo === 'later') {
                        voedingBlok.appendChild(el('p', { 'class': 'nim-uitleg', text: gettext('Vul ik later aan: voeding en prijs ontbreken nog. Je ziet het terug in het recept en onder Aandacht nodig.') }));
                    }
                    blokken.push(voedingBlok);
                }

                // Prijs
                var prijs = el('input', { type: 'text', inputmode: 'decimal', id: 'nim-prijs', 'class': 'form-input nim-prijs', placeholder: gettext('bijvoorbeeld 4,50'), value: st.prijs });
                prijs.addEventListener('input', function () { st.prijs = prijs.value; });
                blokken.push(el('div', { 'class': 'nim-sectie' }, [
                    el('label', { 'class': 'nim-kop', 'for': 'nim-prijs' }, [document.createTextNode(gettext('Prijs per kg')), el('span', { 'class': 'nim-kop__note', text: gettext('mag leeg, dan later') })]),
                    prijs,
                ]));
                return blokken;
            }

            function bewaar() {
                var prijs = leesPrijs(st.prijs);
                if (prijs !== null && isNaN(prijs)) { st.fout = gettext('Vul een prijs in zoals 4,50, of laat het leeg.'); teken(); return; }
                st.bezig = true; st.fout = ''; teken();
                var al = Object.keys(st.al);
                var belofte;
                if (aanvullen) {
                    var body = { category: st.soort, allergens: st.geen ? [] : al, allergen_free: st.geen };
                    // Niet bevestigd (open vragen): uitdrukkelijk false, anders telde "bevat geen
                    // allergenen" als bevestigd terwijl het scherm "Aandacht nodig" belooft.
                    body.allergens_bevestigd = !!st.conf;
                    if (prijs !== null) body.cost_per_kg = prijs;
                    belofte = vraag(UPDATE_URL + opties.ingredient.id + '/update/', body);
                } else {
                    var nieuw = {
                        name: opties.naam, category: st.soort, categorie_gekozen: true,
                        allergens: st.geen ? [] : al, allergen_free: st.geen, allergens_bevestigd: st.conf,
                        auto_allergenen: false, auto_voeding: !!st.voorstel.nevo && st.nevo !== 'later',
                    };
                    if (prijs !== null) nieuw.cost_per_kg = prijs;
                    belofte = vraag(CREATE_URL, nieuw);
                }
                belofte.then(function (r) {
                    if (r.ok) { sluit(r.data); return; }
                    st.bezig = false; st.fout = (r.data && r.data.error) || gettext('Opslaan mislukt, probeer het opnieuw.'); teken();
                }).catch(function () {
                    st.bezig = false; st.fout = gettext('Opslaan mislukt, probeer het opnieuw.'); teken();
                });
            }

            /** De suggesties van de server; een ouder antwoord had alleen "bedoel". */
            function bedoelLijst(v) {
                if (v.bedoel_lijst && v.bedoel_lijst.length) return v.bedoel_lijst;
                return v.bedoel ? [v.bedoel] : [];
            }

            function teken() {
                var v = st.voorstel;
                var titel = aanvullen ? gettext('Aanvullen') : gettext('Nieuw ingrediënt');
                var naam = aanvullen ? opties.ingredient.name : opties.naam;
                var body = el('div', { 'class': 'nim-body' });
                var voet = el('div', { 'class': 'bo-modal-actions nim-voet' });
                if (st.fase === 'laden') {
                    body.appendChild(el('p', { 'class': 'nim-uitleg', text: gettext('Even kijken wat ik herken…') }));
                } else if (st.fase === 'bezet') {
                    // Een gearchiveerd ingrediënt bezet de naam: geen nieuw, de bakker kiest een andere.
                    body.appendChild(el('p', { 'class': 'nim-zin', text: zin(gettext('Er is een gearchiveerd ingrediënt met de naam %(naam)s. Kies een andere naam.'), { naam: v.gearchiveerd }) }));
                    voet.appendChild(el('button', { type: 'button', 'class': 'bo-btn bo-btn-primary', text: gettext('Andere naam typen'), onclick: function () { sluit(null); } }));
                } else if (st.fase === 'bedoel') {
                    // Tot drie bestaande ingrediënten (klikronde productowner 8 dec 2026): de eerste krijgt de
                    // focus, dus Enter kiest hem; "Nee, nieuw" gaat verder naar soort en allergenen.
                    var lijst = bedoelLijst(v);
                    var een = lijst.length === 1;
                    body.appendChild(el('p', { 'class': 'nim-zin', text: een ? gettext('Bedoel je dit ingrediënt?') : gettext('Bedoel je een van deze?') }));
                    var keuzes = el('div', { 'class': 'nim-bedoel', role: 'list' });
                    lijst.forEach(function (b) {
                        keuzes.appendChild(el('button', {
                            type: 'button', 'class': 'nim-bedoel__keuze', role: 'listitem', text: b.name,
                            onclick: function () {
                                sluit({ id: b.id, name: b.name, category: b.category, allergens: b.allergens, cost_per_kg: b.cost_per_kg, bestaand: true });
                            },
                        }));
                    });
                    body.appendChild(keuzes);
                    body.appendChild(el('p', { 'class': 'nim-uitleg', text: een ? gettext('Dat ingrediënt bestaat al, met soort en allergenen.') : gettext('Die ingrediënten bestaan al, met soort en allergenen.') }));
                    voet.appendChild(el('button', { type: 'button', 'class': 'bo-btn bo-btn-secondary', text: gettext('Annuleren'), onclick: function () { sluit(null); } }));
                    voet.appendChild(el('button', { type: 'button', 'class': 'bo-btn bo-btn-secondary', text: zin(gettext('Nee, nieuw: %(naam)s'), { naam: opties.naam }), onclick: function () { st.fase = 'kaart'; teken(); } }));
                } else {
                    kaartBlokken().forEach(function (b) { body.appendChild(b); });
                    if (st.fout) body.appendChild(el('p', { 'class': 'nim-fout', role: 'alert', text: st.fout }));
                    if (!st.conf && !alBevestigd) {
                        body.appendChild(el('p', { 'class': 'nim-hint', text: gettext('Zonder bevestigde allergenen blijft het ingrediënt op Aandacht nodig en krijgt het recept een melding.') }));
                    }
                    voet.appendChild(el('button', { type: 'button', 'class': 'bo-btn bo-btn-secondary', text: gettext('Annuleren'), onclick: function () { sluit(null); } }));
                    var opslaan = el('button', {
                        type: 'button', 'class': 'bo-btn bo-btn-primary' + (st.conf || alBevestigd ? '' : ' nim-let-op'),
                        text: aanvullen
                            ? (st.conf || alBevestigd ? gettext('Opslaan') : gettext('Opslaan, allergenen nog open'))
                            : (st.conf ? gettext('Toevoegen') : gettext('Toevoegen, allergenen nog open')),
                        onclick: bewaar,
                    });
                    if (st.bezig) opslaan.disabled = true;
                    voet.appendChild(opslaan);
                }
                var kaart = el('div', { 'class': 'bo-modal-card nim-kaart', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'nim-titel' }, [
                    el('div', { 'class': 'nim-kopbalk' }, [
                        el('h2', { 'class': 'bo-modal-title', id: 'nim-titel' }, [document.createTextNode(titel + ' '), el('span', { 'class': 'nim-naam', text: naam })]),
                        el('button', { type: 'button', 'class': 'nim-sluit', 'aria-label': gettext('Sluiten'), text: '×', onclick: function () { sluit(null); } }),
                    ]),
                    body, voet,
                ]);
                var oud = overlay.querySelector('.nim-body');
                var scrolBoven = oud ? oud.scrollTop : 0;
                var focusbaarOud = Array.prototype.slice.call(overlay.querySelectorAll('button, input'));
                var focusIndex = focusbaarOud.indexOf(document.activeElement);
                overlay.textContent = '';
                overlay.appendChild(kaart);
                body.scrollTop = scrolBoven;
                // Na elke klik wordt het scherm opnieuw getekend: zet de focus terug op dezelfde plek.
                var focusbaar = kaart.querySelectorAll('button, input');
                // Een nieuwe stap (laden -> bedoel -> kaart): de focus op de eerste keuze, zodat Enter
                // de bovenste suggestie kiest; binnen dezelfde stap blijft hij waar hij was.
                var nieuweFase = st.fase !== st.getekendeFase;
                st.getekendeFase = st.fase;
                if (nieuweFase) focusIndex = -1;
                if (focusIndex >= 0 && focusbaar[focusIndex]) {
                    focusbaar[focusIndex].focus();
                } else if (nieuweFase || !overlay.contains(document.activeElement)) {
                    var eerste = kaart.querySelector('button:not(.nim-sluit):not([disabled])') || kaart.querySelector('button');
                    if (eerste) eerste.focus();
                }
            }

            function start(voorstel) {
                st.voorstel = voorstel;
                if (aanvullen) {
                    var ing = opties.ingredient;
                    st.soort = ing.category || 'overig';
                    (ing.allergens || []).forEach(function (c) { st.al[c] = true; });
                    st.geen = !!ing.allergen_free;
                    // Nog niet bevestigd: de zekere allergenen uit de naam staan aan, zoals bij
                    // aanmaken (notenmix -> Noten; koude blik d89dfcc32, M1). De server weigert
                    // bevestigen zonder die allergenen.
                    if (!alBevestigd) {
                        (voorstel.allergens || []).forEach(function (c) { st.al[c] = true; });
                    }
                    (voorstel.zeker || []).forEach(function (c) { st.al[c] = true; });
                    if (Object.keys(st.al).length) st.geen = false;
                    // Dezelfde open vragen als bij aanmaken; een allergeen dat het ingrediënt al heeft
                    // is "ja", bij een bevestigd ingrediënt is de rest "nee".
                    (voorstel.vragen || []).forEach(function (q) {
                        if (st.al[q.code]) st.ans[q.code] = 'ja';
                        else if (alBevestigd) st.ans[q.code] = 'nee';
                    });
                    st.prijs = ing.cost_per_kg ? String(ing.cost_per_kg).replace('.', ',') : '';
                    st.fase = 'kaart';
                } else {
                    st.soort = voorstel.category || 'overig';
                    (voorstel.allergens || []).forEach(function (c) { st.al[c] = true; });
                    st.fase = voorstel.gearchiveerd ? 'bezet' : (bedoelLijst(voorstel).length ? 'bedoel' : 'kaart');
                }
                teken();
            }

            teken();
            var gegeven = opties.voorstel;
            var naamOfNiets = aanvullen ? opties.ingredient.name : opties.naam;
            if (gegeven) start(gegeven);
            else {
                vraag(VOORSTEL_URL + encodeURIComponent(naamOfNiets)).then(function (r) {
                    if (!r.ok) { sluit(null); return; }
                    start(r.data);
                }).catch(function () { sluit(null); });
            }
        });
    }

    window.NieuwIngredientModal = { open: open, leesPrijs: leesPrijs };
})();
