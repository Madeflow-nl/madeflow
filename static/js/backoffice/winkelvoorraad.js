/**
 * Winkelvoorraad nu: toont de stand per brood en ververst hem elke halve minuut.
 *
 * De eerste stand staat in de pagina (json_script "winkelvoorraad-data"); daarna
 * haalt de component hem op bij data-stand-url. Een mislukte verversing laat de
 * laatste stand staan en zet een melding erboven. Tik op een rij om te tellen:
 * de telling gaat naar data-correctie-url en het antwoord is de nieuwe stand.
 */
document.addEventListener('alpine:init', function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
    var VERVERS_MS = 30000;
    // Dag- en maandnamen volgen de paginataal; Nederlands blijft nl-NL.
    var paginaTaal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    var datumFmt = new Intl.DateTimeFormat(paginaTaal === 'nl' ? 'nl-NL' : paginaTaal, { weekday: 'long', day: 'numeric', month: 'long' });

    function hoofdletter(tekst) {
        return tekst.charAt(0).toUpperCase() + tekst.slice(1);
    }

    Alpine.data('winkelvoorraad', function () {
        return {
            scherm: JSON.parse(document.getElementById('winkelvoorraad-data').textContent),
            fout: false,
            open: null,
            geteld: '',
            bezig: false,
            telFout: '',
            _timer: null,

            init: function () {
                var self = this;
                this._timer = setInterval(function () { self.ververs(); }, VERVERS_MS);
                document.addEventListener('visibilitychange', function () {
                    if (!document.hidden) self.ververs();
                });
            },

            destroy: function () {
                clearInterval(this._timer);
            },

            // Tik op een rij: het telvak klapt open met wat er nu staat.
            wissel: function (brood) {
                this.telFout = '';
                if (this.open === brood.product_id) {
                    this.open = null;
                    return;
                }
                this.open = brood.product_id;
                this.geteld = String(Math.max(0, brood.ligt_er));
            },

            telOp: async function (brood) {
                var aantal = parseInt(this.geteld, 10);
                if (isNaN(aantal) || aantal < 0) return;
                this.bezig = true;
                this.telFout = '';
                try {
                    var resp = await fetch(this.$root.dataset.correctieUrl, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': this.$root.dataset.csrf
                        },
                        credentials: 'same-origin',
                        body: JSON.stringify({ product: brood.product_id, geteld: aantal })
                    });
                    var data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || gettext('Opslaan mislukt.'));
                    this.scherm = data;
                    this.open = null;
                } catch (e) {
                    this.telFout = brood.naam + ': ' + (e.message || gettext('Opslaan mislukt.'));
                }
                this.bezig = false;
            },

            ververs: async function () {
                if (this.open !== null) return; // niet onder een open telvak vandaan verversen
                try {
                    var resp = await fetch(this.$root.dataset.standUrl, {
                        headers: { Accept: 'application/json' },
                        credentials: 'same-origin'
                    });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    this.scherm = await resp.json();
                    this.fout = false;
                } catch (e) {
                    this.fout = true;
                }
            },

            get ondertitel() {
                var dag = hoofdletter(datumFmt.format(new Date(this.scherm.dag + 'T12:00:00')));
                var tijd = this.scherm.bijgewerkt.slice(11, 16);
                var winkel = this.scherm.winkel;
                var delen = [dag, zin(gettext('bijgewerkt %(tijd)s'), { tijd: tijd })];
                if (winkel.aangewezen) {
                    delen.push(winkel.open ? zin(gettext('winkel open tot %(tijd)s'), { tijd: winkel.sluit_om }) : gettext('winkel dicht'));
                }
                return delen.join(' · ');
            },

            get tekorten() {
                return this.scherm.broden.filter(function (brood) { return brood.vrij < 0; });
            },

            // Onder de naam: wat het plan was en wat de wekker meldde.
            planTekst: function (brood) {
                if (!brood.gemeld) return zin(gettext('moest %(gepland)s · wacht op de wekker'), { gepland: brood.gepland });
                return zin(gettext('moest %(gepland)s · werd %(gebakken)s'), { gepland: brood.gepland, gebakken: brood.gebakken });
            },

            tekortTekst: function (brood) {
                var aantal = -brood.vrij;
                return zin(ngettext(
                    '%(naam)s: er is %(aantal)s meer verkocht of gereserveerd dan er ligt. Tel het brood en corrigeer.',
                    '%(naam)s: er zijn %(aantal)s meer verkocht of gereserveerd dan er ligt. Tel het brood en corrigeer.',
                    aantal
                ), { naam: brood.naam, aantal: aantal });
            },

            dagTitel: function (dag) {
                return hoofdletter(datumFmt.format(new Date(dag.datum + 'T12:00:00')));
            }
        };
    });
});
