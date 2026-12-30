/* ───────────────────────────────────────────
   Wijzig-modal van één vaste bestelling (backoffice)
   PLAN_HERHALING_WIJZIGEN_BAKKER. De inhoud komt als fragment van
   /herhalingen/<id>/wijzigen/ (templates/recurring_orders/partials/_wijzig_modal.html)
   met de formulierdata als json (recurring_orders/services/wijzig_formulier.py):
   prijzen, besteltijd en dagen van de KLANT, nooit van de ingelogde medewerker.
   Opslaan gaat in één call naar POST /api/order-schedules/<id>/wijzig/.
   De schil (openen, sluiten, laden) leeft in recurring-list.js.
   ─────────────────────────────────────────── */

window.recurringWijzig = function (root) {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    var locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    var bron = root.querySelector('#rec-wijzig-data');
    var data = JSON.parse(bron ? bron.textContent : '{}');
    var volgnummer = 0;

    function metSleutel(regel) {
        volgnummer += 1;
        return Object.assign({ key: 'r' + volgnummer }, regel);
    }

    // Wat er echt opgeslagen wordt: leeg of 0 wordt 1, meer dan 999 wordt 999
    // (koude blik 3 okt, bevinding 6). Scherm, bevestiging en payload rekenen hiermee.
    function aantal(regel) {
        var n = parseInt(regel.quantity, 10);
        if (!n || n < 1) return 1;
        return Math.min(999, n);
    }

    // De eerste leesbare melding uit een (geneste) DRF-fout, bv. {"ritme": {"weekday_mask": ["..."]}}.
    function eersteTekst(waarde) {
        if (!waarde) return '';
        if (typeof waarde === 'string') return waarde;
        var lijst = Array.isArray(waarde) ? waarde : Object.keys(waarde).map(function (k) { return waarde[k]; });
        for (var i = 0; i < lijst.length; i++) {
            var t = eersteTekst(lijst[i]);
            if (t) return t;
        }
        return '';
    }

    // Zoals de mail de regel noemt: naam, maat en opties ("test1 klein (gesneden)").
    function regelNaam(regel) {
        var naam = regel.naam + (regel.variant ? ' ' + regel.variant : '');
        var opties = (regel.opties || []).map(function (o) { return o.name; }).join(', ').toLowerCase();
        return opties ? naam + ' (' + opties + ')' : naam;
    }

    // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
    function bedrag(waarde) {
        return window.BoBedrag.bedrag(waarde);
    }

    // De stand bij openen, om te zien of er iets veranderde (Opslaan pas dan actief).
    function stand(self) {
        return JSON.stringify({
            regels: self.regels.map(function (r) {
                return [r.product_id, aantal(r), r.opties.map(function (o) { return o.id; }), r.custom_text];
            }),
            locatie: self.locatieId,
            ritme: [self.ritme.frequency, self.ritme.weekday_mask.slice().sort(), self.ritme.interval_days],
            datum: self.volgendeKeer
        });
    }

    var component = {
        data: data,
        regels: (data.regels || []).map(metSleutel),
        locatieId: data.locatie_id,
        ritme: {
            frequency: data.ritme.frequency,
            weekday_mask: (data.ritme.weekday_mask || []).slice(),
            interval_days: data.ritme.interval_days
        },
        volgendeKeer: data.volgende_keer,
        weekdagen: locale === 'nl-NL'
            ? ['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo']
            : [0, 1, 2, 3, 4, 5, 6].map(function (i) {
                return new Date(2024, 0, 1 + i).toLocaleDateString(locale, { weekday: 'short' });
            }),
        fout: '',
        veldFout: {},
        verouderd: false,
        bezig: false,
        mailKeuzeOpen: false,
        datumAangeraakt: false,
        naOpslaan: '',
        _begin: '',

        isGewijzigd: function () {
            return stand(this) !== this._begin;
        },

        ritmeLabel: function () {
            var self = this;
            var optie = (data.ritmes || []).filter(function (o) { return o.value === self.ritme.frequency; })[0];
            return optie ? optie.label.toLowerCase() : '';
        },

        periodeLabel: function () {
            return (data.periode_labels || {})[this.ritme.frequency] || gettext('Per keer');
        },

        regelTotaal: function (regel) {
            if (regel.stukprijs === null || regel.stukprijs === undefined) return gettext('Prijs op aanvraag');
            return bedrag(parseFloat(regel.stukprijs) * aantal(regel));
        },

        totaal: function () {
            var som = 0;
            this.regels.forEach(function (r) {
                if (r.stukprijs !== null && r.stukprijs !== undefined) som += parseFloat(r.stukprijs) * aantal(r);
            });
            return bedrag(som);
        },

        minder: function (regel) {
            regel.quantity = Math.max(1, aantal(regel) - 1);
        },

        meer: function (regel) {
            regel.quantity = Math.min(999, aantal(regel) + 1);
        },

        weg: function (regel) {
            // Minimaal één product: de server weigert een lege vaste bestelling ook.
            if (this.regels.length <= 1) return;
            this.regels = this.regels.filter(function (r) { return r.key !== regel.key; });
        },

        wisselDag: function (idx) {
            var mask = this.ritme.weekday_mask;
            var plek = mask.indexOf(idx);
            if (plek >= 0) mask.splice(plek, 1); else mask.push(idx);
        },

        locatieSleutel: function () {
            return data.bezorging ? 'bezorg' : String(this.locatieId);
        },

        // De dagen die de klant bij dit afhaalpunt kan kiezen (zijn besteltijd, open
        // dagen, sluitingen; server-side berekend). Datumveld: begrenzen met min/max,
        // een dag ertussen die niet kan geeft een melding bij het veld (3 okt, 2b).
        kiesbareDagen: function () {
            return (data.datums || {})[this.locatieSleutel()] || [];
        },

        eersteDag: function () {
            var dagen = this.kiesbareDagen();
            return dagen.length ? dagen[0].iso : '';
        },

        laatsteDag: function () {
            var dagen = this.kiesbareDagen();
            return dagen.length ? dagen[dagen.length - 1].iso : '';
        },

        // Alleen toetsen als datum of afhaalpunt veranderde: de huidige afspraak zelf
        // staat al vast, ook als die dag nu buiten het venster valt.
        ritmeGewijzigd: function () {
            var b = data.ritme;
            return this.ritme.frequency !== b.frequency
                || this.ritme.weekday_mask.slice().sort().join(',') !== (b.weekday_mask || []).slice().sort().join(',')
                || (this.ritme.frequency === 'custom_interval' && parseInt(this.ritme.interval_days, 10) !== b.interval_days);
        },

        datumNietKiesbaar: function () {
            var huidig = this.volgendeKeer;
            if (huidig === data.volgende_keer && this.locatieId === data.locatie_id) return false;
            if (!huidig) return true;
            return !this.kiesbareDagen().some(function (d) { return d.iso === huidig; });
        },

        // ── Product toevoegen via de gedeelde productkiezer ──────────
        // De kiezer staat als eigen overlay in overview.html (pas gemount bij openen)
        // en stuurt `rec-wijzig-product` naar window; prijzen per categorie van de klant.
        openKiezer: function () {
            this.openWijzigKiezer(data.price_category_slug || 'retail', data.incl_btw !== false);
        },

        // Een kiezer-regel met hetzelfde product, dezelfde opties en tekst telt op;
        // anders een nieuwe regel. Het bedrag is de catalogusprijs van de categorie
        // van de klant; na opslaan rekent de server (met eventuele klantkorting).
        voegToe: function (detail) {
            if (!detail || !detail.productId) return;
            var productId = detail.variantId || detail.productId;
            var optieIds = (detail.optionIds || []).slice().sort();
            var tekst = detail.customText || '';
            var bestaand = this.regels.filter(function (r) {
                return r.product_id === productId
                    && r.custom_text === tekst
                    && r.opties.map(function (o) { return o.id; }).sort().join(',') === optieIds.join(',');
            })[0];
            var aantal = parseInt(detail.qty, 10) || 1;
            if (bestaand) {
                bestaand.quantity = Math.min(999, bestaand.quantity + aantal);
                return;
            }
            var product = detail.product || {};
            this.regels.push(metSleutel({
                product_id: productId,
                naam: product.name || '',
                variant: detail.variant ? detail.variant.name : '',
                opties: (detail.options || []).map(function (o) { return { id: o.id, name: o.name }; }),
                custom_text: tekst,
                quantity: aantal,
                stukprijs: this.kiezerPrijs(detail),
                foto: detail.imageUrl || '',
                nieuw: true
            }));
        },

        kiezerPrijs: function (detail) {
            if (data.incl_btw !== false) return (detail.unitPrice || 0).toFixed(2);
            var slug = data.price_category_slug || 'retail';
            var bron = detail.variant || detail.product || {};
            var prijs = bron.prices && bron.prices[slug] ? parseFloat(bron.prices[slug].excl) || 0 : 0;
            (detail.options || []).forEach(function (o) { prijs += parseFloat(o.price_adjustment) || 0; });
            if (detail.customText && detail.product) prijs += parseFloat(detail.product.custom_text_fee) || 0;
            return prijs.toFixed(2);
        },

        // ── Opslaan: één POST, alleen wat veranderde ────────────────
        // Bestaande regels sturen alleen product en aantal (de server houdt opties en
        // tekst vast); een nieuwe regel stuurt zijn opties en tekst expliciet mee.
        payload: function () {
            var begin = JSON.parse(this._begin);
            var nu = JSON.parse(stand(this));
            var uit = { klaarstaande_order: data.klaarstaande_order || '' };
            if (JSON.stringify(nu.regels) !== JSON.stringify(begin.regels)) {
                uit.lines = this.regels.map(function (r) {
                    var regel = { product_id: r.product_id, quantity: aantal(r) };
                    // Bestaande regel met zijn id (koude blik 3 okt): de server koppelt
                    // dan precies deze regel en houdt zijn opties en tekst vast.
                    if (r.line_id) regel.line_id = r.line_id;
                    if (r.nieuw) {
                        regel.selected_option_ids = r.opties.map(function (o) { return o.id; });
                        regel.custom_text = r.custom_text;
                    }
                    return regel;
                });
            }
            if (nu.locatie !== begin.locatie && !data.bezorging) uit.pickup_location_id = this.locatieId;
            if (JSON.stringify(nu.ritme) !== JSON.stringify(begin.ritme)) {
                uit.ritme = {
                    frequency: this.ritme.frequency,
                    weekday_mask: this.ritme.weekday_mask.slice().sort(),
                    interval_days: this.ritme.frequency === 'custom_interval'
                        ? (parseInt(this.ritme.interval_days, 10) || null) : null
                };
            }
            // Alleen een datum die de bakker zelf koos. Een onaangeroerde datum bij een
            // ritmewissel meesturen verzette de klaarstaande bestelling (koude blik
            // ronde 2, A); de server rekent de volgende keer dan zelf uit.
            // Bij een ritmewissel telt een aangeraakte dag altijd als eerste keer, ook als
            // hij gelijk is aan de oude (koude blik ronde 4).
            if (nu.datum !== begin.datum || (uit.ritme && this.datumAangeraakt && this.volgendeKeer)) {
                uit.pickup_date = this.volgendeKeer;
            }
            return uit;
        },

        // Opslaan vraagt eerst of de klant een mail krijgt (patroon _modal_save_mail.html);
        // zonder e-mailadres alleen Opslaan, met de zin dat er geen mail gaat.
        // Zelfde regels als de server (FrequencyUpdateSerializer): anders kon je opslaan
        // en kreeg je alleen "Controleer de invoer." terug.
        ritmeOngeldig: function () {
            if (this.ritme.frequency === 'specific_weekdays') return this.ritme.weekday_mask.length === 0;
            if (this.ritme.frequency === 'custom_interval') {
                var dagen = parseInt(this.ritme.interval_days, 10);
                return !dagen || dagen < 1 || dagen > 365;
            }
            return false;
        },

        kanOpslaan: function () {
            return this.isGewijzigd() && !this.bezig && !this.verouderd && !this.naOpslaan
                && !this.datumNietKiesbaar() && !this.ritmeOngeldig();
        },

        opslaan: function () {
            if (!this.kanOpslaan()) return;
            this.mailKeuzeOpen = true;
        },

        // Het verschil in de woorden van de bakker, voor de mail-keuze.
        verschil: function () {
            var self = this;
            var regels = [];
            var voor = {};
            data.regels.forEach(function (r) {
                var k = r.product_id + '|' + r.opties.map(function (o) { return o.id; }).sort().join(',');
                voor[k] = { naam: regelNaam(r), aantal: (voor[k] ? voor[k].aantal : 0) + r.quantity };
            });
            var na = {};
            this.regels.forEach(function (r) {
                var k = r.product_id + '|' + r.opties.map(function (o) { return o.id; }).sort().join(',');
                na[k] = { naam: regelNaam(r), aantal: (na[k] ? na[k].aantal : 0) + aantal(r) };
            });
            Object.keys(na).forEach(function (k) {
                if (!voor[k]) regels.push(zin(gettext('%(naam)s: %(aantal)sx erbij'), { naam: na[k].naam, aantal: na[k].aantal }));
                else if (voor[k].aantal !== na[k].aantal) regels.push(na[k].naam + ': ' + voor[k].aantal + ' → ' + na[k].aantal);
            });
            Object.keys(voor).forEach(function (k) {
                if (!na[k]) regels.push(zin(gettext('%(naam)s: eraf'), { naam: voor[k].naam }));
            });
            var p = this.payload();
            if (p.pickup_location_id) {
                var naam = function (id) {
                    var loc = data.locaties.filter(function (l) { return l.id === id; })[0];
                    return loc ? loc.name : '';
                };
                regels.push(zin(gettext('Afhaalpunt: %(van)s → %(naar)s'), { van: naam(data.locatie_id), naar: naam(this.locatieId) }));
            }
            if (p.ritme) {
                var label = function (f) {
                    var o = data.ritmes.filter(function (r) { return r.value === f; })[0];
                    return o ? o.label : f;
                };
                regels.push(zin(gettext('Ritme: %(van)s → %(naar)s'), { van: label(data.ritme.frequency), naar: label(this.ritme.frequency) }));
            }
            if (p.pickup_date) regels.push(zin(gettext('Volgende keer: %(van)s → %(naar)s'), { van: self.datumLabel(data.volgende_keer), naar: self.datumLabel(this.volgendeKeer) }));
            if ((p.lines || p.pickup_location_id) && data.melding.soort === 'mee') {
                // Alles of niets op de klaarstaande bestelling: is het nieuwe punt die dag
                // dicht, dan gaat er niets mee en zeggen we dat nu al (E2E 3 okt).
                var punt = data.locaties.filter(function (l) { return l.id === self.locatieId; })[0];
                var dag = new Date(data.melding.datum + 'T00:00:00');
                var iso = dag.getDay() === 0 ? 7 : dag.getDay();
                var dicht = p.pickup_location_id && punt && punt.open_days && punt.open_days.length
                    && punt.open_days.indexOf(iso) < 0;
                if (dicht) {
                    regels.push(zin(gettext('%(nummer)s (%(datum)s) blijft zoals hij was: %(punt)s is die dag dicht'), {
                        nummer: data.melding.order_number,
                        datum: self.datumLabel(data.melding.datum),
                        punt: punt.name
                    }));
                } else {
                    regels.push(zin(gettext('Geldt ook voor %(nummer)s'), { nummer: data.melding.order_number }));
                }
            }
            return regels;
        },

        datumLabel: function (iso) {
            var d = new Date(iso + 'T00:00:00');
            if (isNaN(d.getTime())) return iso;
            return d.toLocaleDateString(locale, { weekday: 'short', day: 'numeric', month: 'short' });
        },

        bevestig: function (mailKlant) {
            if (this.bezig) return;
            var self = this;
            this.mailKeuzeOpen = false;
            this.bezig = true;
            this.fout = '';
            this.veldFout = {};
            this.verouderd = false;
            var payload = this.payload();
            payload.mail_klant = !!mailKlant;
            window.recurringApiCall('POST', '/api/order-schedules/' + data.schedule_id + '/wijzig/', payload)
                .then(function (response) {
                    if (response.ok) {
                        return response.json().catch(function () { return {}; }).then(function (body) {
                            var klaar = body && body.klaarstaande;
                            if (klaar && !klaar.toegepast) {
                                // Opgeslagen, maar de klaarstaande bestelling kon het niet dragen:
                                // zeggen, niet stil herladen (koude blik 3 okt, bevinding 2).
                                self.bezig = false;
                                self.naOpslaan = zin(gettext('Opgeslagen. De bestelling van %(datum)s (%(nummer)s) blijft zoals hij was (%(reden)s). De wijziging geldt vanaf de keer erna.'), {
                                    datum: klaar.datum_tekst,
                                    nummer: klaar.order_number,
                                    reden: klaar.reden
                                });
                                return;
                            }
                            // Lijst, paneel en "+"-chips kloppen pas na een herlaad, zoals bij Stoppen.
                            window.location.reload();
                        });
                    }
                    return response.json().catch(function () { return {}; }).then(function (body) {
                        self.bezig = false;
                        self.toonFout(response.status, body || {});
                    });
                })
                .catch(function () {
                    self.bezig = false;
                    self.fout = gettext('Opslaan lukte niet: geen verbinding. Probeer het opnieuw.');
                });
        },

        // 409: de klaarstaande bestelling veranderde intussen, dus de melding klopt niet
        // meer; herladen toont de nieuwe stand. 400: bij het veld waar het over gaat.
        toonFout: function (status, body) {
            if (status === 409) {
                this.verouderd = true;
                this.fout = body.detail || gettext('De vaste bestelling is intussen veranderd. Laad hem opnieuw.');
                return;
            }
            var velden = ['lines', 'pickup_location_id', 'ritme', 'pickup_date'];
            var veld = body.veld || velden.filter(function (v) { return body[v]; })[0];
            var tekst = body.detail || eersteTekst(veld && body[veld]) || zin(gettext('Opslaan lukte niet (status %(status)s).'), { status: status });
            if (veld) this.veldFout[veld] = String(tekst);
            else this.fout = String(tekst);
        }
    };
    // De beginstand op het gewone object, vóór Alpine het reactief maakt. Een init()
    // die reactieve staat leest, draait binnen het x-html-effect van de schil: elke
    // wijziging zou dan de hele modal opnieuw renderen en terugzetten.
    component._begin = stand(component);
    return component;
};

/* ── Schil van de wijzig-modal: openen, sluiten, laden, productkiezer ──────
   Gedeeld door het overzicht (/herhalingen/, recurringOverview in
   recurring-list.js) en de klantkaart (customers/_partials/_recurring.html),
   met de markup in recurring_orders/partials/_wijzig_schil.html. */
window.recurringWijzigSchil = function () {
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    return {
        // Wijzig-modal (PLAN_HERHALING_WIJZIGEN_BAKKER): het fragment pas laden bij openen,
        // zodat lijst en paneel er niet zwaarder van worden. Inhoud en opslaan: recurring-wijzig.js.
        wijzigOpen: false,
        wijzigLaden: false,
        wijzigHtml: '',
        wijzigFout: '',
        wijzigId: null,
        _wijzigTerug: null,
        // Productkiezer boven de wijzig-modal: categorie-slug en btw van de KLANT.
        wijzigKiezer: { open: false, slug: 'retail', incl: true },

        openWijzigKiezer: function (slug, incl) {
            this.wijzigKiezer = { open: true, slug: slug, incl: incl };
        },

        sluitWijzigKiezer: function () {
            this.wijzigKiezer.open = false;
        },

        openWijzig: function (id) {
            var self = this;
            this._wijzigTerug = document.activeElement;
            this.wijzigId = id;
            this.wijzigOpen = true;
            this.wijzigLaden = true;
            this.wijzigFout = '';
            this.wijzigHtml = '';
            fetch('/herhalingen/' + id + '/wijzigen/', {
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            })
                .then(function (resp) {
                    if (resp.redirected) throw new Error('sessie-verlopen');
                    if (!resp.ok) throw new Error('status ' + resp.status);
                    return resp.text();
                })
                .then(function (html) {
                    if (self.wijzigId !== id) return;
                    var tmp = document.createElement('div');
                    tmp.innerHTML = html;
                    if (!tmp.querySelector('[data-rec-wijzig]')) throw new Error('geen-fragment');
                    self.wijzigHtml = html;
                    self.wijzigLaden = false;
                    self.$nextTick(function () {
                        var eerste = document.querySelector('[data-rec-wijzig] button, [data-rec-wijzig] select');
                        if (eerste) eerste.focus();
                    });
                })
                .catch(function (err) {
                    if (self.wijzigId !== id) return;
                    self.wijzigLaden = false;
                    self.wijzigFout = (err && err.message === 'sessie-verlopen')
                        ? gettext('Je sessie is verlopen. Laad de pagina opnieuw en probeer het nog eens.')
                        : gettext('Kon de vaste bestelling niet laden. Probeer het opnieuw.');
                });
        },

        sluitWijzig: function () {
            if (!this.wijzigOpen) return;
            this.wijzigOpen = false;
            this.wijzigId = null;
            this.wijzigHtml = '';
            this.wijzigFout = '';
            var terug = this._wijzigTerug;
            this._wijzigTerug = null;
            if (terug && typeof terug.focus === 'function') terug.focus();
        }
    };
};
