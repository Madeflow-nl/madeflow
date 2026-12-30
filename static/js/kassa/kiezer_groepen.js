/**
 * Kassa: tegels per categorie één keer bouwen, daarna alleen tonen of verbergen
 * (PLAN_KASSA_HANDHELD COMMIT_10b).
 *
 * Een categoriewissel gooide de tegels weg en bouwde de nieuwe categorie opnieuw: ~400-480 ms op de
 * Sunmi L2s. Nu houdt de kiezer één platte lijst gebouwde tegels bij (`kgTegels`, in de volgorde van
 * de productlijst; de x-for in orders/_product_picker.html, alleen op de kassa). Elke tegel draagt
 * zijn categorieën in `data-k`; één stijlregel per kiezer verbergt wat niet bij de open categorie
 * hoort. Een wissel schrijft dus alleen die regel. "Alles" en "Losse verkoop" lopen nog via de
 * gewone lijst (`filteredProducts`).
 *
 * Zoeken (wens productowner 15 dec): ook als tegels, niet meer via de lijstweergave. Die bouwde bij één letter
 * alle treffers als rij en gooide de tegels weg: 5,6-7,4 s op de Sunmi, leegmaken nog 650 ms. Nu draagt
 * elke tegel ook `p<id>` in `data-k`; de stijlregel toont alleen de eerste ZOEK_MAX treffers (letterlijk
 * eerst, via `order`) en bouwt wat daarvan nog niet gebouwd is. Leegmaken zet alleen de regel terug.
 *
 * Gebruik: `x-data="kassaKiezerGroepen(productPicker({...}))"` op de kassakiezers. Bewust plat en
 * zonder eigen scope: een x-data op de grid maakte elke binding duurder (Sunmi +300 ms bij het
 * openen), een geneste x-for per categorie bouwde de eerste groep twee keer, en `$watch('products')`
 * loopt diep door alle producten. Hier volgt een ondiep effect alleen de verwijzing naar `products`
 * (de kiezer wijst de lijst altijd opnieuw toe) en `activeCategory`.
 *
 * Alleen wat in beeld komt (handheld, de productowner 11 dec "1a"): een categorie die nog niet gebouwd is, krijgt
 * eerst EERST tegels (handheld: 21 in beeld). De rest bouwt de kiezer in rustige tijd erachteraan
 * (`requestIdleCallback`, niet binnen 1,5 s na een aanraking, vier tegels per keer), en meteen als er
 * naar het eind gescrold wordt. Op Verkoop bouwt hij pas na het openen ook van de andere categorieën de
 * eerste EERST vooruit; hun rest volgt pas als die categorie open gaat. Een nieuwe productlijst (eerst de
 * bewaarde, dan de verse; andere prijscategorie) houdt de gebouwde tegels: de x-for op id werkt ze bij.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    'use strict';

    var PER_KEER = 4;
    var EERST = 24;
    var PER_SCROL = 12;
    var BIJNA_EIND_PX = 600;
    var WACHT_MS = 4000;
    var RUST_NA_TIK_MS = 1500;
    var ZOEK_MAX = 24;
    var teller = 0;
    var rustTot = 0;

    // Na elke aanraking even niets vooruit bouwen: een tik, het blad of het mandje gaat altijd voor.
    if (window.addEventListener) {
        window.addEventListener('pointerdown', function () { rustTot = Date.now() + RUST_NA_TIK_MS; },
            { capture: true, passive: true });
    }

    // Alleen in echt rustige tijd: geen timeout, die dwong een stukje af midden in een tik (Sunmi:
    // keuzeblad 450-670 ms tegen ~230). Zonder requestIdleCallback (Safari 14): een gewone timer.
    function rustig(fn) {
        var wacht = rustTot - Date.now();
        if (wacht > 0) { setTimeout(function () { rustig(fn); }, wacht); return; }
        if (window.requestIdleCallback) window.requestIdleCallback(fn);
        else setTimeout(fn, 50);
    }

    function ruw(x) { return window.Alpine ? window.Alpine.raw(x) : x; }

    function hoortBij(p, slug) { return !!p.categories && p.categories.indexOf(slug) !== -1; }

    function zonderGroep(slug, producten) {
        return !slug || slug === 'all' || slug === '__diversen__' || !producten.length;
    }

    function zoekterm(self) { return (self.productSearch || '').trim(); }

    function cssTekst(s) { return String(s).replace(/["\\\n]/g, '\\$&'); }

    /** Voegt de tegelgroepen toe aan een productPicker-object, vóór Alpine het reactief maakt. */
    window.kassaKiezerGroepen = function (kiezer) {
        var nr = ++teller;
        var gebouwd = {};   // product-id -> true
        var klaar = {};     // categorie -> alle tegels gebouwd
        var ronde = 0;
        var stijl = null;

        kiezer.kgTegels = [];

        kiezer.kgZonderGroep = function (slug) { return !zoekterm(this) && zonderGroep(slug, this.products); };

        // Zoeken blijft in de tegels (de lijstweergave van product-picker.js is op de Sunmi te zwaar).
        Object.defineProperty(kiezer, 'useTileView', { get: function () { return true; }, enumerable: true, configurable: true });

        // Categorieën en id van een tegel voor de stijlregel ([data-k~="slug"], [data-k~="p12"]).
        kiezer.kgSleutel = function (p) { return (p.categories || []).join(' ') + ' p' + p.id; };

        // De platte lijst opnieuw uit de productlijst: gebouwde tegels plus hele klare categorieën.
        function herlijst(self) {
            var lijst = ruw(self.products).filter(function (p) {
                if (gebouwd[p.id]) return true;
                for (var c in klaar) { if (hoortBij(p, c)) { gebouwd[p.id] = true; return true; } }
                return false;
            });
            self.kgTegels = lijst;
        }

        function voegToe(self, producten) {
            if (!producten.length) return;
            producten.forEach(function (p) { gebouwd[p.id] = true; });
            herlijst(self);
        }

        function ongebouwd(self, slug) {
            return ruw(self.products).filter(function (p) { return hoortBij(p, slug) && !gebouwd[p.id]; });
        }

        function aantalGebouwd(self, slug) {
            return ruw(self.products).filter(function (p) { return hoortBij(p, slug) && gebouwd[p.id]; }).length;
        }

        // Tot n tegels van een categorie erbij; is daarmee alles gebouwd, dan is de categorie klaar.
        function bouw(self, slug, n) {
            var rest = ongebouwd(self, slug);
            if (rest.length <= n) klaar[slug] = true;
            voegToe(self, rest.slice(0, n));
        }

        // Hoeveel tegels er in beeld passen: één keer gemeten aan een gebouwde tegel (handheld ~27, de balie
        // meer), met EERST als ondergrens zolang er nog niets te meten is.
        var inBeeld = 0;
        function eerst(self) {
            if (inBeeld) return inBeeld;
            var t = self.$el && self.$el.querySelector ? self.$el.querySelector('.k-tegelvak') : null;
            var grid = t && t.closest ? t.closest('.pos-product-grid') : null;
            if (!grid || !t.getClientRects().length) return EERST;
            var r = t.getBoundingClientRect();
            var g = grid.getBoundingClientRect();
            if (!r.width || !r.height) return EERST;
            var kolommen = Math.max(1, Math.round(g.width / r.width));
            var rijen = Math.ceil(Math.max(0, window.innerHeight - Math.max(0, g.top)) / r.height) + 1;
            inBeeld = Math.max(EERST, kolommen * rijen);
            return inBeeld;
        }

        function openSlug(self) {
            var slug = self.activeCategory;
            return zonderGroep(slug, self.products) || klaar[slug] ? null : slug;
        }

        // Eén werkrij per kiezer, alleen in rustige tijd: eerst de rest van de open categorie, daarna
        // (Verkoop, na het openen) de eerste EERST van elke andere categorie.
        var gepland = false;
        var vooruitAan = false;
        function plan(self) {
            if (gepland) return;
            gepland = true;
            rustig(function () { gepland = false; stap(self); });
        }

        function stap(self) {
            if (!self.products.length) return;
            var open = openSlug(self);
            if (open) { bouw(self, open, PER_KEER); plan(self); return; }
            if (!vooruitAan) return;
            var cats = self.categories || [];
            for (var i = 0; i < cats.length; i++) {
                var slug = cats[i].slug;
                if (klaar[slug]) continue;
                var nog = Math.min(eerst(self), aantalGebouwd(self, slug) + ongebouwd(self, slug).length) - aantalGebouwd(self, slug);
                if (nog <= 0) continue;
                bouw(self, slug, Math.min(PER_KEER, nog));
                plan(self);
                return;
            }
        }

        // De eerste ZOEK_MAX treffers in de volgorde van filteredProducts (letterlijk eerst).
        function toonZoek(self) {
            var treffers = self.filteredProducts.slice(0, ZOEK_MAX);
            var kg = '[data-kg="' + nr + '"] ';
            var regel = kg + '[data-k]{display:none}';
            treffers.forEach(function (p, i) {
                var k = kg + '.k-tegelvak[data-k~="p' + cssTekst(p.id) + '"]';
                regel += k + '{display:contents}' + k + '>*{order:' + (i - ZOEK_MAX) + '}';
            });
            if (stijl) stijl.textContent = regel;
            voegToe(self, treffers.filter(function (p) { return !gebouwd[p.id]; }).map(ruw));
        }

        function toon(self, slug) {
            if (zoekterm(self)) { toonZoek(self); return; }
            if (stijl) {
                stijl.textContent = zonderGroep(slug, self.products)
                    ? '[data-kg="' + nr + '"] [data-k]{display:none}'
                    : '[data-kg="' + nr + '"] [data-k]:not([data-k~="' + cssTekst(slug) + '"]){display:none}';
            }
            if (zonderGroep(slug, self.products) || klaar[slug]) return;
            var nog = eerst(self) - aantalGebouwd(self, slug);
            if (nog > 0) bouw(self, slug, nog);
            if (!klaar[slug]) plan(self);
        }

        // Scrolt de medewerker naar het eind van een half gebouwde categorie: meteen een stuk erbij.
        var scrolWacht = false;
        function bijScrol(self, e) {
            if (scrolWacht || !openSlug(self) || !self.$el || !self.$el.getClientRects || !self.$el.getClientRects().length) return;
            var doel = e && e.target && e.target.nodeType === 1 ? e.target : document.documentElement;
            // Alleen de pagina of een scroller om de kiezer heen (niet de balk met snelknoppen).
            if (doel !== document.documentElement && !(doel.contains && doel.contains(self.$el))) return;
            if (doel.scrollTop + doel.clientHeight < doel.scrollHeight - BIJNA_EIND_PX) return;
            scrolWacht = true;
            requestAnimationFrame(function () {
                scrolWacht = false;
                var open = openSlug(self);
                if (open) bouw(self, open, PER_SCROL);
            });
        }

        // Alleen op Verkoop: daar wisselt de medewerker de hele dag.
        function vooruit(self) {
            if (!self.$el || !self.$el.closest || !self.$el.closest('[data-panel="verkoop"]')) return;
            var mijn = ++ronde;
            setTimeout(function () {
                if (mijn !== ronde) return;
                vooruitAan = true;
                plan(self);
            }, WACHT_MS);
        }

        var eigenInit = kiezer.init;
        kiezer.init = function () {
            var self = this;
            var uit = eigenInit ? eigenInit.apply(this, arguments) : undefined;
            if (this.$el && this.$el.setAttribute && document.head) {
                this.$el.setAttribute('data-kg', String(nr));
                stijl = document.createElement('style');
                stijl.setAttribute('data-kg-stijl', String(nr));
                document.head.appendChild(stijl);
            }
            if (document.addEventListener) {
                document.addEventListener('scroll', function (e) { bijScrol(self, e); }, { capture: true, passive: true });
            }
            var vorigeLijst = null;
            // Het werk zelf buiten het effect: anders gaat het effect ook op kgTegels letten.
            window.Alpine.effect(function () {
                var lijst = self.products;
                var slug = self.activeCategory;
                self.productSearch; // eslint-disable-line no-unused-expressions -- volgen: zoeken toont treffers
                queueMicrotask(function () {
                    var nieuw = ruw(lijst) !== vorigeLijst;
                    vorigeLijst = ruw(lijst);
                    if (nieuw) herlijst(self);
                    toon(self, slug);
                    if (nieuw) vooruit(self);
                });
            });
            return uit;
        };
        return kiezer;
    };
})();
