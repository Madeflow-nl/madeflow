// Limieten-modal: de dag-instelling is de draaiknop en wint van week en periode
// (voorrangsregel, docs/features/voorraadlimiet-per-periode.md); de planning
// staat eronder als informatie. Gedeeld component: matrix, cap-weigering,
// productlijst en quick view openen 'm. Als Alpine.store zodat elk ander
// component 'm kan openen; de partial
// templates/backoffice/includes/_limits_modal.html rendert de inhoud en zet de
// url-templates (echte {% url %}-waarden) via x-init.
//
// De cijfers rekenen tijdens typen client-side mee (nul verzoeken). Die
// berekening is uitsluitend een voorbeeld: na opslaan wint altijd de
// server-response, want die telt de orders die intussen binnenkwamen.
document.addEventListener('alpine:init', function () {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    // Datums en getallen volgen de paginataal.
    const lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    const locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    Alpine.store('limitsModal', {
        open: false,
        loading: false,
        error: '',
        productId: null,
        // De capacity_root uit de breakdown-response: de lagen leven op de root
        // (parent bij een variant), dus schrijven gaat DAARNAAR, niet naar het
        // (mogelijk variant-)productId waarmee de modal geopend werd.
        rootId: null,
        productName: '',
        date: '',
        // De draaiknop: wat de bakker voor DEZE dag intypt, plus de twee
        // server-getallen waar de herberekening op leunt.
        dayInput: '',
        dayCapacity: null,
        dayOrdered: 0,
        // Het deel van dayOrdered dat extra uit de matrix is (winkel).
        dayExtra: 0,
        // De planningslagen (vaste daglimiet, week, dekkende periodes).
        planLayers: [],
        // De bereide-stand-laag en het vastlegmoment, alleen gevuld als het deeg
        // vastligt. Dan vervangt de stand de hele planning (server is leidend) en
        // worden de velden hieronder read-only, net als op de webshop.
        prepared: null,
        preparedSince: null,
        effectiveAvailable: null,
        saving: false,
        saveError: '',
        // Volgnummer tegen races: alleen de nieuwste fetch mag de staat zetten
        // (snel datum-bladeren mag geen oudere response laten winnen).
        _fetchSeq: 0,
        // Gezet door de partial (x-init) met echte {% url %}-waarden (pk=0).
        breakdownUrlTemplate: '',
        editUrlTemplate: '',
        manageUrlTemplate: '',
        overrideUrlTemplate: '',
        // POST /api/dough-pools/<pk>/day-kilos/ : de kilo's van EEN bak.
        dayKilosUrlTemplate: '',
        csrfToken: '',

        // date = fulfilment-datum (ophaaldag), YYYY-MM-DD. De aanroeper rekent
        // een eventuele bakdag zelf om (matrix: selectedDay + lead).
        show: function (productId, productName, date) {
            this.productId = productId;
            this.productName = productName;
            this.date = date || this.isoDate(new Date());
            this.open = true;
            this.fetchBreakdown();
        },
        close: function () { this.open = false; },
        prevDay: function () { this.shiftDay(-1); },
        nextDay: function () { this.shiftDay(1); },
        shiftDay: function (delta) {
            this.date = this.addDays(this.date, delta);
            this.fetchBreakdown();
        },
        fetchBreakdown: async function () {
            var seq = ++this._fetchSeq;
            this.loading = true;
            this.error = '';
            try {
                var url = this.breakdownUrlTemplate.replace('/0/', '/' + this.productId + '/')
                    + '?date=' + this.date;
                var resp = await fetch(url);
                if (seq !== this._fetchSeq) return;  // een nieuwere fetch won
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var data = await resp.json();
                if (seq !== this._fetchSeq) return;
                this.applyBreakdown(data);
            } catch (e) {
                if (seq !== this._fetchSeq) return;
                this.planLayers = [];
                this.prepared = null;
                this.preparedSince = null;
                this.dayInput = '';
                this.dayCapacity = null;
                this.dayOrdered = 0;
                this.dayExtra = 0;
                this.effectiveAvailable = null;
                this.error = gettext('De limieten konden niet geladen worden. Probeer het opnieuw.');
            }
            if (seq === this._fetchSeq) this.loading = false;
        },
        applyBreakdown: function (data) {
            // Server is de waarheid; input-velden mee-initialiseren zodat
            // dirty-detectie tegen de server-waarde loopt, niet tegen invoer.
            this.rootId = data.root_id;
            var alle = data.layers || [];
            var dag = alle.filter(function (laag) { return laag.kind === 'day_override'; })[0];
            this.dayCapacity = dag ? dag.capacity : null;
            // ordered = geclaimd (besteld + extra uit de matrix), laag.extra is
            // het deel extra; rekenen gaat dus altijd op ordered.
            this.dayOrdered = dag ? dag.ordered : 0;
            this.dayExtra = dag && dag.extra ? dag.extra : 0;
            this.dayInput = this.dayCapacity === null ? '' : String(this.dayCapacity);
            // rowKey draagt het volgnummer van DEZE fetch. Zonder dat is de
            // sleutel van een week-rij ("week-2026-07-20") gelijk voor twee
            // producten en voor twee dagen in dezelfde week; Alpine hergebruikt
            // de rij dan en het restant blijft stil op de oude waarde staan
            // terwijl de store al klopt. Verse sleutel = verse rij.
            // De bereide stand is geen bewerkbare planningsrij: ligt het deeg
            // vast, dan is DAT het dak en volgt het venster de server (net als de
            // webshop). We houden 'm apart, buiten planLayers.
            this.prepared = alle.filter(function (laag) { return laag.kind === 'prepared'; })[0] || null;
            this.preparedSince = data.prepared_since || null;
            var seq = this._fetchSeq;
            this.planLayers = alle
                .filter(function (laag) { return laag.kind !== 'day_override' && laag.kind !== 'prepared'; })
                .map(function (laag) {
                    laag.input = laag.capacity === null ? '' : String(laag.capacity);
                    laag.rowKey = seq + '-' + laag.kind + '-'
                        + (laag.period_id || laag.window_start);
                    // De pot rekent in kilo's per BAK, niet in stuks per venster:
                    // elke bak krijgt zijn eigen veld, want de uitzondering hangt
                    // aan de bakdag.
                    if (laag.kind === 'pool' && laag.pool) {
                        laag.bakken = laag.pool.bakken.map(function (bak) {
                            return {
                                date: bak.date,
                                // "95" typt prettiger dan "95.000"; de vergelijking
                                // loopt op getal, niet op tekst.
                                input: String(Number(bak.kilos)),
                                kilos: bak.kilos,
                                isOverride: bak.is_override,
                                scheduleKilos: bak.schedule_kilos
                            };
                        });
                    }
                    return laag;
                });
            this.effectiveAvailable = data.effective_available;
            this.saveError = '';
        },

        // -- live herberekening (spiegelt de motor; nul netwerkverzoeken) --
        readInt: function (raw) {
            if (raw === '' || raw === null || raw === undefined) return null;
            var n = parseInt(raw, 10);
            return isNaN(n) || n < 0 ? null : n;
        },
        get dayCap() { return this.readInt(this.dayInput); },
        // Wat een planningslaag begrenst, gegeven wat de bakker NU getypt heeft.
        // De server streept override-dagen weg uit week en periode. Typt hij de
        // dag-instelling weg, dan telt deze dag weer mee; zet hij er juist een,
        // dan valt hij eruit. De vaste daglimiet gaat alleen over deze dag zelf
        // en verschuift dus nooit.
        planOrdered: function (laag) {
            if (laag.kind === 'day_fixed') return laag.ordered;
            var opServer = this.dayCapacity !== null;
            var nu = this.dayCap !== null;
            if (opServer === nu) return laag.ordered;
            if (nu) return Math.max(0, laag.ordered - this.dayOrdered);
            return laag.ordered + this.dayOrdered;
        },
        // Zelfde verschuiving als planOrdered, voor het deel extra.
        planExtra: function (laag) {
            var extra = laag.extra || 0;
            if (laag.kind === 'day_fixed') return extra;
            var opServer = this.dayCapacity !== null;
            var nu = this.dayCap !== null;
            if (opServer === nu) return extra;
            if (nu) return Math.max(0, extra - this.dayExtra);
            return extra + this.dayExtra;
        },
        // "besteld 32 + winkel 10 = 42 gebruikt" onder elke stuks-laag.
        gebruiktTekst: function (laag) {
            if (laag.extra === null || laag.extra === undefined) return '';
            var gebruikt = this.planOrdered(laag);
            var extra = this.planExtra(laag);
            var waarden = { besteld: gebruikt - extra, winkel: extra, gebruikt: gebruikt };
            var cap = this.readInt(laag.input);
            if (cap !== null && gebruikt > cap) {
                waarden.boven = gebruikt - cap;
                return zin(gettext('besteld %(besteld)s + winkel %(winkel)s = %(gebruikt)s gebruikt, %(boven)s boven je limiet'), waarden);
            }
            return zin(gettext('besteld %(besteld)s + winkel %(winkel)s = %(gebruikt)s gebruikt'), waarden);
        },
        planRest: function (laag) {
            var cap = this.readInt(laag.input);
            if (cap === null) return '-';
            return String(Math.max(0, cap - this.planOrdered(laag)));
        },
        // Exact de voorrangsregel: is er een dag-instelling, dan is dat de
        // uitkomst; anders het minimum over de planningslagen met een limiet.
        // De lagen die bij een dag-instelling blijven meetellen: alleen de
        // deegpot. De kilo's zijn het dak, een dag-instelling kan daaronder
        // alleen strenger zijn (beslissing 3 in docs/features/deegcap-automatisch.md).
        potLagen: function () {
            return this.planLayers.filter(function (laag) { return laag.kind === 'pool'; });
        },
        // Ligt het deeg vast, dan is de bereide stand het dak en vervangt het de
        // planning helemaal (zoals op de webshop). Het getal volgt dan de server;
        // client-side herrekenen heeft geen zin. De velden blijven open (mockup,
        // akkoord productowner 13 dec): de bakker zet ze alvast voor volgende week.
        get deegVast() { return !!this.prepared; },
        // "Het deeg ligt vast sinds <dag> <tijd>." Dag en tijd uit het
        // vastlegmoment in de paginataal; zonder moment een kortere zin.
        get deegVastMelding() {
            if (!this.deegVast) return '';
            var waarden = { dag: '', tijd: '' };
            if (this.preparedSince) {
                var d = new Date(this.preparedSince);
                waarden.dag = new Intl.DateTimeFormat(locale, { weekday: 'long' }).format(d);
                waarden.tijd = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' }).format(d);
            }
            if (!waarden.dag) return gettext('Het deeg ligt vast. Te koop is alleen nog wat je extra voor de winkel bakt.');
            return zin(gettext('Het deeg ligt vast sinds %(dag)s %(tijd)s. Te koop is alleen nog wat je extra voor de winkel bakt.'), waarden);
        },
        get effectiveClient() {
            if (this.deegVast) return this.effectiveAvailable;
            var self = this;
            var lagen = this.dayCap !== null ? this.potLagen() : this.planLayers;
            var resten = this.dayCap !== null ? [Math.max(0, this.dayCap - this.dayOrdered)] : [];
            lagen.forEach(function (laag) {
                var cap = self.readInt(laag.input);
                if (cap === null) return;
                resten.push(Math.max(0, cap - self.planOrdered(laag)));
            });
            return resten.length ? Math.min.apply(null, resten) : null;
        },
        get bindendeLaag() {
            if (this.deegVast) return null;
            var self = this;
            var lagen = this.dayCap !== null ? this.potLagen() : this.planLayers;
            var drempel = this.dayCap !== null ? Math.max(0, this.dayCap - this.dayOrdered) : null;
            var beste = null;
            lagen.forEach(function (laag) {
                var cap = self.readInt(laag.input);
                if (cap === null) return;
                var rest = Math.max(0, cap - self.planOrdered(laag));
                if (drempel !== null && rest >= drempel) return;
                if (beste === null || rest < beste.rest) beste = { laag: laag, rest: rest };
            });
            return beste ? beste.laag : null;
        },
        // De bindende stuks-laag als getallen: cap, gebruikt, waarvan extra, naam.
        // null voor de pot (kilo's) of als er niets bindt.
        get bindendeCijfers() {
            var laag = this.bindendeLaag;
            if (this.dayCap !== null && laag === null) {
                return { naam: gettext('dag-instelling'), cap: this.dayCap, gebruikt: this.dayOrdered, extra: this.dayExtra };
            }
            if (!laag || laag.kind === 'pool' || laag.extra === null || laag.extra === undefined) return null;
            return {
                naam: this.limietNaam(laag),
                cap: this.readInt(laag.input),
                gebruikt: this.planOrdered(laag),
                extra: this.planExtra(laag)
            };
        },
        get uitkomstZin() {
            var n = this.effectiveClient;
            if (this.deegVast) {
                if (n === null) return gettext('Er is op deze dag geen limiet actief; de webshop verkoopt onbeperkt.');
                return zin(gettext('De webshop kan op deze dag nog %(aantal)s %(product)s verkopen.'), { aantal: n, product: this.productName });
            }
            if (n === null) return gettext('Er is op deze dag geen limiet actief; de webshop verkoopt onbeperkt.');
            var c = this.bindendeCijfers;
            if (!c) return zin(gettext('De webshop kan op deze dag nog %(aantal)s %(product)s verkopen.'), { aantal: n, product: this.productName });
            return zin(gettext('De webshop kan nog %(aantal)s %(product)s verkopen: %(naam)s %(cap)s, besteld %(besteld)s, winkel %(winkel)s.'),
                { aantal: n, product: this.productName, naam: c.naam, cap: c.cap, besteld: c.gebruikt - c.extra, winkel: c.extra });
        },
        get uitkomstWaarom() {
            if (this.deegVast) return '';
            if (this.effectiveClient === null) return '';
            var c = this.bindendeCijfers;
            if (c && c.gebruikt > c.cap) {
                return zin(gettext('Je bakt %(gebruikt)s, dat is %(boven)s boven je %(naam)s. De bestellingen die er al zijn blijven gewoon staan; de webshop neemt alleen geen nieuwe meer aan.'),
                    { gebruikt: c.gebruikt, boven: c.gebruikt - c.cap, naam: c.naam });
            }
            var laag = this.bindendeLaag;
            if (this.dayCap !== null && laag === null) {
                return gettext('Dit komt uit je instelling voor deze dag; die wint van je week- en periodelimiet.');
            }
            return laag ? this.komtUit(laag) : '';
        },
        // Meldingen: de dag-instelling blokkeert niets, maar duwt de bakker wel
        // over zijn plan heen. Het getal is een projectie (de andere dagen plus
        // wat deze dag maximaal wordt), zodat het meebeweegt tijdens typen.
        get meldingen() {
            if (this.deegVast) return [];
            if (this.dayCap !== null) {
                var self = this;
                var uit = [];
                this.planLayers.forEach(function (laag) {
                    var cap = self.readInt(laag.input);
                    // De pot heeft geen venstertotaal en geen "boven je planning";
                    // die melding gaat over een limiet die de bakker zelf zette.
                    if (laag.kind === 'pool') return;
                    if (cap === null || laag.ordered_total === null) return;
                    var andereDagen = Math.max(0, laag.ordered_total - self.dayOrdered);
                    var straks = andereDagen + Math.max(self.dayOrdered, self.dayCap);
                    if (straks <= cap) return;
                    uit.push({
                        key: laag.kind + '-' + (laag.period_id || laag.window_start),
                        tekst: self.meldingZin(laag, straks, cap)
                    });
                });
                return uit;
            }
            return [];
        },
        // Ligt het deeg vast, dan blijft alles bewerkbaar (productowner 14 dec: "niks
        // frustrerender dan iets moeten aanpassen en dat het systeem zegt dat kan
        // niet"). De bereide stand bepaalt dan wat de webshop op deze dag
        // verkoopt; deze zinnen zeggen wat een wijziging wel en niet doet, en waar
        // de bakker heen moet om op deze dag echt meer of minder te verkopen.
        // Opslaan vraagt geen bevestiging: er gaat niets verloren en geen
        // bestelling verandert.
        get deegVastMeldingen() {
            if (!this.deegVast) return [];
            var self = this;
            var waarden = { datum: this.fmtShort(this.date), aantal: this.effectiveAvailable, product: this.productName };
            var uit = [];
            if (this.dayCap !== this.dayCapacity) {
                uit.push({ key: 'dag', tekst: zin(gettext('Voor %(datum)s verandert dit niets meer: het deeg is al gemaakt en de webshop verkoopt nog %(aantal)s %(product)s. Meer verkopen op die dag? Zet meer extra voor de winkel in de productie; dan maak je er deeg bij. Minder? Zet daar de extra lager. Bestellingen die er al zijn blijven staan.'), waarden) });
            }
            var planGewijzigd = this.layersToSave().some(function (laag) { return self.isDirty(laag); })
                || this.potLagen().some(function (laag) { return (laag.bakken || []).some(function (bak) { return self.bakDirty(bak); }); });
            if (planGewijzigd) {
                uit.push({ key: 'plan', tekst: zin(gettext('Dit geldt voor de dagen waarvan het deeg nog niet vastligt. Voor %(datum)s blijft het %(aantal)s.'), waarden) });
            }
            return uit;
        },
        meldingZin: function (laag, straks, cap) {
            if (laag.kind === 'week') {
                return zin(gettext('Hiermee kom je deze week op %(straks)s terwijl je weeklimiet %(cap)s is.'), { straks: straks, cap: cap });
            }
            return zin(gettext('Hiermee kom je in de periode %(periode)s op %(straks)s terwijl je limiet voor die periode %(cap)s is.'),
                { periode: this.rowWindow(laag), straks: straks, cap: cap });
        },

        // -- opslaan (twee bestaande schrijfpaden, geen nieuwe route) --
        parsedInput: function (laag) {
            return laag.input === '' ? null : parseInt(laag.input, 10);
        },
        isDirty: function (laag) {
            return this.parsedInput(laag) !== laag.capacity;
        },
        save: async function () {
            this.saving = true;
            this.saveError = '';
            var self = this;
            try {
                var patch = {};
                var periodDirty = [];
                this.layersToSave().forEach(function (laag) {
                    if (!self.isDirty(laag)) return;
                    if (laag.kind === 'day_fixed') patch.daily_capacity = self.parsedInput(laag);
                    else if (laag.kind === 'week') patch.weekly_capacity = self.parsedInput(laag);
                    else if (laag.kind === 'period') periodDirty.push(laag);
                });
                if (periodDirty.length) {
                    patch.period_limits = await this.mergedPeriodLimits(periodDirty);
                }
                if (Object.keys(patch).length) {
                    await this.request('PATCH', this.manageUrl, patch);
                }
                if (this.dayCap !== this.dayCapacity) {
                    await this.request('PUT', this.overrideUrl, {
                        date: this.date,
                        capacity: this.dayCap
                    });
                }
                await this.saveBakken();
                await this.fetchBreakdown();
                window.dispatchEvent(new CustomEvent('limits-saved', {
                    detail: { productId: this.productId, date: this.date }
                }));
            } catch (e) {
                this.saveError = this.humanSaveError(e);
            }
            this.saving = false;
        },
        // De stuks-lagen gaan via de product-PATCH; de pot heeft zijn eigen
        // schrijfpad in kilo's per bak (saveBakken), dus die valt hier af.
        layersToSave: function () {
            return this.planLayers.filter(function (laag) { return laag.kind !== 'pool'; });
        },
        // -- de pot: kilo's per bak --
        // Leeg veld = terug naar het weekschema (kilos: null), "0" = die bak
        // gaat niet door. Dat onderscheid is de reden dat leeg niet als nul mag
        // binnenkomen.
        bakDirty: function (bak) {
            var ruw = String(bak.input).trim();
            // Leeg betekent "terug naar het weekschema": alleen een verandering
            // als er nu een uitzondering staat.
            if (ruw === '') return !!bak.isOverride;
            return Number(ruw.replace(',', '.')) !== Number(bak.kilos);
        },
        bakKilos: function (bak) {
            var ruw = String(bak.input).trim().replace(',', '.');
            return ruw === '' ? null : ruw;
        },
        saveBakken: async function () {
            var self = this;
            var potten = this.potLagen();
            for (var i = 0; i < potten.length; i++) {
                var laag = potten[i];
                if (!laag.pool || !laag.bakken) continue;
                var url = this.dayKilosUrlTemplate.replace('/0/', '/' + laag.pool.pool_id + '/');
                for (var j = 0; j < laag.bakken.length; j++) {
                    var bak = laag.bakken[j];
                    if (!self.bakDirty(bak)) continue;
                    await self.request('POST', url, {
                        date: bak.date,
                        kilos: self.bakKilos(bak)
                    });
                }
            }
        },
        // De pot-detailregel: wat er in de bak zit, en wat er nog bij kan.
        potVerbruikTekst: function (laag) {
            if (!laag.pool) return '';
            var besteld = Number(laag.pool.ordered_kilos);
            var extra = Number(laag.pool.extra_kilos);
            return zin(gettext('besteld %(besteld)s kg + extra %(extra)s kg = %(gebruikt)s kg gebruikt'),
                { besteld: this.kg(besteld), extra: this.kg(extra), gebruikt: this.kg(besteld + extra) });
        },
        // De kilo's die er NU in de bakken zitten: wat de bakker intypt telt
        // meteen mee, net als bij de stuks-rijen. Een leeg of onleesbaar veld
        // valt terug op de serverwaarde (leeg = terug naar het weekschema, en
        // dat getal kent de modal pas na opslaan).
        potKilosNu: function (laag) {
            var bakken = laag.bakken || [];
            return bakken.reduce(function (som, bak) {
                var ruw = String(bak.input).trim().replace(',', '.');
                var getal = ruw === '' ? NaN : Number(ruw);
                return som + (isNaN(getal) ? Number(bak.kilos) : getal);
            }, 0);
        },
        // Hoeveel er boven de bak uit gebakken wordt. De vrije ruimte in de
        // payload is op nul gecapt (een bak kan niet negatief vol zijn), dus het
        // verschil komt uit de kilo's van de bakken zelf.
        potOverKilos: function (laag) {
            if (!laag.pool) return 0;
            var erin = Number(laag.pool.ordered_kilos) + Number(laag.pool.extra_kilos);
            return erin - this.potKilosNu(laag);
        },
        potOverPot: function (laag) {
            return this.potOverKilos(laag) > 0;
        },
        potRuimteTekst: function (laag) {
            if (!laag.pool) return '';
            if (this.potOverPot(laag)) {
                return zin(gettext('%(kg)s kg boven de pot'), { kg: this.kg(this.potOverKilos(laag)) });
            }
            // Vrij volgt de server (``free_kilos``: holds meegerekend, de bak van
            // deze afhaaldag), plus wat de bakker hier bijtypt of weghaalt.
            var bakken = laag.bakken || [];
            var opServer = bakken.reduce(function (som, bak) { return som + Number(bak.kilos); }, 0);
            var bijgetypt = this.potKilosNu(laag) - opServer;
            var vrij = Math.max(0, Number(laag.pool.free_kilos) + bijgetypt);
            // Stuks met het deeg van DIT brood (``kilos_per_piece``), niet het
            // verbruik van de hele pot gedeeld door de stuks van één product:
            // dat gaf bij lichte en zware broden in één pot veel te weinig.
            // Zonder ingetypte kilo's het aantal van de server zelf, zodat de
            // regel nooit afwijkt van de teller; zonder gewicht ook.
            var perStuk = Number(laag.pool.kilos_per_piece);
            var stuks = Math.abs(bijgetypt) < 1e-9 || !(perStuk > 0)
                ? Math.max(0, laag.available)
                : Math.floor((vrij + 1e-9) / perStuk);
            return zin(ngettext('%(kg)s kg vrij, %(aantal)s stuk', '%(kg)s kg vrij, %(aantal)s stuks', stuks),
                { kg: this.kg(vrij), aantal: stuks });
        },
        potBronTekst: function (bak) {
            if (!bak.isOverride) return gettext('weekschema');
            return zin(gettext('uitzondering, weekschema %(kg)s'), { kg: this.kg(bak.scheduleKilos) });
        },
        // Nederlandse komma in de weergave; de invoer blijft een punt, want dat
        // is wat een number-input en de serializer verwachten.
        kg: function (waarde) {
            var n = Number(waarde);
            if (isNaN(n)) return String(waarde);
            return n.toLocaleString(locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
        },
        bakLabel: function (bak) {
            return zin(gettext('bak %(datum)s'), { datum: this.fmtShort(bak.date) });
        },
        // De product-PATCH synct period_limits als VOLLEDIGE lijst (rijen die
        // ontbreken worden verwijderd). De modal ziet alleen dekkende periodes,
        // dus: eerst alle bestaande rijen ophalen en de wijziging op id mergen.
        mergedPeriodLimits: async function (dirtyLayers) {
            var resp = await fetch(this.manageUrl);
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            var product = await resp.json();
            var all = product.period_limits || [];
            var byId = {};
            var self = this;
            dirtyLayers.forEach(function (laag) { byId[laag.period_id] = self.parsedInput(laag); });
            var result = [];
            all.forEach(function (rij) {
                if (!(rij.id in byId)) {
                    result.push(rij);
                } else if (byId[rij.id] !== null) {
                    rij.capacity = byId[rij.id];
                    result.push(rij);
                }
                // leeg veld: rij weglaten = periode-limiet verwijderd
            });
            return result;
        },
        request: async function (method, url, body) {
            var resp = await fetch(url, {
                method: method,
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this.csrfToken
                },
                body: JSON.stringify(body)
            });
            if (!resp.ok) {
                var detail = null;
                try { detail = await resp.json(); } catch (parseError) { detail = null; }
                var err = new Error('HTTP ' + resp.status);
                err.detail = detail;
                throw err;
            }
            return resp;
        },
        humanSaveError: function (e) {
            if (e && e.detail) {
                var eerste = Object.values(e.detail)[0];
                var tekst = Array.isArray(eerste) ? eerste[0] : String(eerste);
                if (tekst) return tekst;
            }
            return gettext('Opslaan is niet gelukt. Controleer de waarden en probeer het opnieuw.');
        },

        // -- datum-helpers (lokaal, geen UTC-shift zoals toISOString) --
        isoDate: function (d) {
            var m = String(d.getMonth() + 1).padStart(2, '0');
            var day = String(d.getDate()).padStart(2, '0');
            return d.getFullYear() + '-' + m + '-' + day;
        },
        addDays: function (iso, delta) {
            var d = new Date(iso + 'T00:00:00');
            d.setDate(d.getDate() + delta);
            return this.isoDate(d);
        },

        // -- presentatie-helpers --
        // Schrijf- en instellingen-URLs wijzen naar de capacity_root (waar de
        // lagen leven), niet naar een variant-id; val terug op productId tot de
        // eerste breakdown-response de root heeft geleverd.
        get writeId() {
            return this.rootId || this.productId;
        },
        get editUrl() {
            return this.editUrlTemplate.replace('/0/', '/' + this.writeId + '/');
        },
        get manageUrl() {
            return this.manageUrlTemplate.replace('/0/', '/' + this.writeId + '/');
        },
        get overrideUrl() {
            return this.overrideUrlTemplate.replace('/0/', '/' + this.writeId + '/');
        },
        get dateLabel() {
            if (!this.date) return '';
            return new Intl.DateTimeFormat(locale, {
                weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'
            }).format(new Date(this.date + 'T00:00:00'));
        },
        get dayHint() {
            if (!this.date) return '';
            var dag = new Intl.DateTimeFormat(locale, {
                weekday: 'long', day: 'numeric', month: 'long'
            }).format(new Date(this.date + 'T00:00:00'));
            return zin(gettext('stuks, alleen op %(dag)s'), { dag: dag });
        },
        fmtShort: function (iso) {
            return new Intl.DateTimeFormat(locale, {
                weekday: 'short', day: 'numeric', month: 'short'
            }).format(new Date(iso + 'T00:00:00'));
        },
        rowLabel: function (laag) {
            if (laag.kind === 'day_fixed') return gettext('Daglimiet');
            if (laag.kind === 'week') return gettext('Weeklimiet');
            if (laag.kind === 'pool') return gettext('Deegpot');
            return gettext('Periodelimiet');
        },
        // De naam van een stuks-laag middenin een zin (in het Nederlands met kleine letter).
        limietNaam: function (laag) {
            if (laag.kind === 'day_fixed') return gettext('daglimiet');
            if (laag.kind === 'week') return gettext('weeklimiet');
            return gettext('periodelimiet');
        },
        komtUit: function (laag) {
            if (laag.kind === 'day_fixed') return gettext('Dit komt uit je vaste daglimiet.');
            if (laag.kind === 'week') return gettext('Dit komt uit je weeklimiet.');
            if (laag.kind === 'pool') return gettext('Dit komt uit de kilo\'s deeg in je pot.');
            return gettext('Dit komt uit je periodelimiet.');
        },
        get titel() {
            return zin(gettext('Limieten: %(naam)s'), { naam: this.productName });
        },
        rowWindow: function (laag) {
            if (laag.kind === 'day_fixed') return gettext('elke dag');
            return zin(gettext('%(van)s t/m %(tot)s'), { van: this.fmtShort(laag.window_start), tot: this.fmtShort(laag.window_end) });
        }
    });
});
