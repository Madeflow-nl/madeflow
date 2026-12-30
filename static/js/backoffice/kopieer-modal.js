/**
 * Kopieer-modal van de dag-quickview: extra's van een eerdere dag naar de
 * gekozen dag, met voorbeeld vooraf. Alpine.store('kopieerModal'); openen met
 * $store.kopieerModal.show('YYYY-MM-DD'). Na kopiëren gaat het event
 * 'stock-copied' uit, waarop de matrix de dag opnieuw ophaalt.
 *
 * Endpoints (production/views_qv.py): recent-stock-dates (dagen tot en met
 * vandaag met extra's) en copy-stock (voorbeeld: true = alleen laten zien).
 */
document.addEventListener('alpine:init', function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
    // Dag- en maandnamen volgen de paginataal; Nederlands blijft nl-NL.
    var paginaTaal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    var kortFmt = new Intl.DateTimeFormat(paginaTaal === 'nl' ? 'nl-NL' : paginaTaal, { weekday: 'short', day: 'numeric', month: 'short' });

    Alpine.store('kopieerModal', {
        recentUrl: '',
        copyUrl: '',
        csrfToken: '',
        open: false,
        doel: '',
        dagen: [],
        bron: '',
        voorbeeld: null,
        laden: false,
        bezig: false,
        fout: '',
        _seq: 0,

        show: async function (doel) {
            this.doel = doel;
            this.open = true;
            this.dagen = [];
            this.bron = '';
            this.voorbeeld = null;
            this.fout = '';
            this.laden = true;
            try {
                var resp = await fetch(this.recentUrl);
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var data = await resp.json();
                this.dagen = (data.dates || []).filter(function (d) { return d.date !== doel; });
            } catch (e) {
                this.fout = gettext('De dagen konden niet geladen worden. Probeer het opnieuw.');
            }
            this.laden = false;
        },
        close: function () {
            this.open = false;
        },
        kort: function (iso) {
            return iso ? kortFmt.format(new Date(iso + 'T12:00:00')) : '';
        },
        get titel() {
            return zin(gettext("Kopieer extra's naar %(dag)s"), { dag: this.kort(this.doel) });
        },
        // Elke keuze haalt het voorbeeld op; alleen het antwoord op de laatste
        // keuze telt (volgnummer), zodat snel klikken geen oude lijst toont.
        kies: async function (bron) {
            this.bron = bron;
            this.voorbeeld = null;
            this.fout = '';
            var seq = ++this._seq;
            var data = await this._post(true);
            if (seq !== this._seq) return;
            if (data && data.success) {
                this.voorbeeld = data;
            } else if (data) {
                this.fout = data.message || gettext('Het voorbeeld kon niet geladen worden.');
            }
        },
        get regels() {
            if (!this.voorbeeld) return [];
            var volgorde = { overschreven: 0, nieuw: 1, gelijk: 2 };
            return this.voorbeeld.regels
                .filter(function (r) { return r.status !== 'overgeslagen'; })
                .sort(function (a, b) { return volgorde[a.status] - volgorde[b.status]; });
        },
        get overgeslagen() {
            if (!this.voorbeeld) return '';
            var namen = this.voorbeeld.regels
                .filter(function (r) { return r.status === 'overgeslagen'; })
                .map(function (r) { return r.naam; });
            if (!namen.length) return '';
            return zin(gettext('%(aantal)s overgeslagen: %(namen)s (gearchiveerd).'), { aantal: namen.length, namen: namen.join(', ') });
        },
        get samenvatting() {
            if (!this.voorbeeld) return '';
            var v = this.voorbeeld;
            var waarden = { dag: this.kort(this.doel), nieuw: v.nieuw, overschreven: v.overschreven, gelijk: v.gelijk };
            if (!v.gelijk) return zin(gettext("Dit vervangt de extra's van %(dag)s: %(nieuw)s nieuw, %(overschreven)s overschreven."), waarden);
            return zin(ngettext(
                "Dit vervangt de extra's van %(dag)s: %(nieuw)s nieuw, %(overschreven)s overschreven, %(gelijk)s blijft gelijk.",
                "Dit vervangt de extra's van %(dag)s: %(nieuw)s nieuw, %(overschreven)s overschreven, %(gelijk)s blijven gelijk.",
                v.gelijk
            ), waarden);
        },
        get samenvattingWaarom() {
            if (!this.voorbeeld) return '';
            return zin(gettext('Producten die op %(bron)s geen extra hadden, laten we op %(doel)s staan zoals ze zijn.'), { bron: this.kort(this.bron), doel: this.kort(this.doel) });
        },
        kopieer: async function () {
            if (this.bezig || !this.voorbeeld) return;
            this.bezig = true;
            var data = await this._post(false);
            this.bezig = false;
            if (data && data.success) {
                showToast('success', data.message);
                window.dispatchEvent(new CustomEvent('stock-copied', { detail: { date: this.doel } }));
                this.close();
            } else if (data) {
                this.fout = data.message || gettext('Kopiëren mislukt.');
            }
        },
        _post: async function (voorbeeld) {
            try {
                var resp = await fetch(this.copyUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrfToken },
                    body: JSON.stringify({ source_date: this.bron, target_date: this.doel, voorbeeld: voorbeeld })
                });
                return await resp.json();
            } catch (e) {
                this.fout = voorbeeld ? gettext('Het voorbeeld kon niet geladen worden.') : gettext('Kopiëren mislukt.');
                return null;
            }
        }
    });
});
