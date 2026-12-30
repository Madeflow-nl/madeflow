// @ts-nocheck
/**
 * Generieke pointer-events drag-herorden helper (touch + muis, één code-pad).
 *
 * "Rijen maken ruimte"-model: tijdens het slepen herordent de helper niet de
 * DOM zelf, maar meldt hij verschuivingen terug via `onMove(from, to)`. De
 * caller muteert dan zijn eigen reactieve lijst (bv. een Alpine-array), waarna
 * het framework de rijen verschuift. Zo blijft het framework eigenaar van de
 * DOM en ontstaat er geen reconciliatie-conflict (zie tripwire COMMIT_4: zelf
 * DOM-rijen verplaatsen botst met Alpine x-for).
 *
 * Mechaniek: pointerdown op het handvat tilt een floating clone op die de
 * cursor/vinger volgt. De opgepakte rij krijgt (via de caller, op basis van
 * `onStart`) een gedimde placeholder-stijl en schuift als "gat" mee naar de
 * doelpositie. Per animatieframe wordt hooguit één verschuiving toegepast
 * (rustige timing, geen geflikker, en de render loopt niet achter de events
 * aan). Op pointerup meldt `onEnd` dat de definitieve volgorde vaststaat.
 *
 * De clone wordt ontdaan van framework-directives (`stripDirectives`) zodat een
 * MutationObserver (Alpine) de gekopieerde inhoud niet leegmaakt.
 *
 * `touch-action: none` op het handvat (CSS) voorkomt dat slepen met scrollen
 * botst. COMMIT_5 hergebruikt deze helper voor de categorie-drag.
 *
 * Safari 14+ compatible.
 */

function createPointerDrag(options) {
    var list = options.list;
    var handleSelector = options.handleSelector;
    var rowSelector = options.rowSelector;
    var keyAttr = options.keyAttr || 'data-sort-id';
    var onStart = options.onStart;
    var onMove = options.onMove;
    var onEnd = options.onEnd;

    var clone = null;
    var offsetY = 0;
    var dragKey = null;
    var latestY = 0;
    var rafId = null;

    function rows() {
        return Array.prototype.slice.call(list.querySelectorAll(rowSelector));
    }

    function indexOfKey(all, key) {
        for (var i = 0; i < all.length; i++) {
            if (all[i].getAttribute(keyAttr) === key) return i;
        }
        return -1;
    }

    // Strip framework-directives (x-*, :*, @*) van de clone en alle kinderen,
    // anders maakt Alpine's MutationObserver de gekopieerde inhoud leeg.
    function stripDirectives(root) {
        var nodes = [root].concat(Array.prototype.slice.call(root.querySelectorAll('*')));
        nodes.forEach(function (node) {
            Array.prototype.slice.call(node.attributes || []).forEach(function (attr) {
                var name = attr.name;
                if (name.charAt(0) === ':' || name.charAt(0) === '@' || name.indexOf('x-') === 0) {
                    node.removeAttribute(name);
                }
            });
        });
    }

    function onPointerDown(event) {
        if (event.button != null && event.button !== 0) return; // alleen primair
        if (!event.target || !event.target.closest) return;
        var handle = event.target.closest(handleSelector);
        if (!handle || !list.contains(handle)) return;
        var row = handle.closest(rowSelector);
        if (!row) return;
        if (rows().length < 2) return; // niets te slepen
        event.preventDefault();

        dragKey = row.getAttribute(keyAttr);
        var rect = row.getBoundingClientRect();
        offsetY = event.clientY - rect.top;
        clone = row.cloneNode(true);
        stripDirectives(clone);
        clone.classList.add('sort-clone');
        clone.style.width = rect.width + 'px';
        clone.style.left = rect.left + 'px';
        clone.style.top = rect.top + 'px';
        document.body.appendChild(clone);
        latestY = event.clientY;

        if (onStart) onStart(dragKey);
        document.addEventListener('pointermove', onPointerMove);
        document.addEventListener('pointerup', onPointerUp, { once: true });
    }

    function onPointerMove(event) {
        latestY = event.clientY;
        if (clone) clone.style.top = (event.clientY - offsetY) + 'px'; // clone volgt direct
        if (rafId == null) rafId = requestAnimationFrame(processMove);
    }

    // Eén verschuiving per frame: de render (Alpine) is dan bijgewerkt voor de
    // volgende meting, zodat indices kloppen en er geen dubbele move ontstaat.
    function processMove() {
        rafId = null;
        if (!clone) return;
        var all = rows();
        var cur = indexOfKey(all, dragKey);
        if (cur === -1) return;
        var desired = 0;
        for (var i = 0; i < all.length; i++) {
            if (i === cur) continue;
            var box = all[i].getBoundingClientRect();
            if (box.top + box.height / 2 < latestY) desired++;
        }
        if (desired !== cur && onMove) onMove(cur, desired);
    }

    function onPointerUp() {
        document.removeEventListener('pointermove', onPointerMove);
        if (rafId != null) { cancelAnimationFrame(rafId); rafId = null; }
        if (clone) { clone.remove(); clone = null; }
        var key = dragKey;
        dragKey = null;
        if (onEnd) onEnd(key);
    }

    list.addEventListener('pointerdown', onPointerDown);

    return {
        destroy: function () {
            list.removeEventListener('pointerdown', onPointerDown);
            document.removeEventListener('pointermove', onPointerMove);
            if (rafId != null) { cancelAnimationFrame(rafId); rafId = null; }
            if (clone) { clone.remove(); clone = null; }
            dragKey = null;
        }
    };
}

export { createPointerDrag };
