/* Welkomblok: het filmpje in het bolletje speelt zonder geluid; een klik start het met
 * geluid vanaf het begin, een tweede klik pauzeert. Zonder JS staan de controls van de
 * browser er gewoon (die halen we hier pas weg).
 *
 * Safari 14 is de ondergrond: geen optional chaining, geen nullish coalescing.
 */
(function () {
    "use strict";

    var stil = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var knoppen = document.querySelectorAll("[data-welkom-video]");

    for (var i = 0; i < knoppen.length; i++) {
        (function (knop) {
            var video = knop.querySelector("video");
            if (!video) return;
            video.controls = false;
            if (!stil) {
                var poging = video.play();
                if (poging && poging.catch) poging.catch(function () {});
            }
            var metGeluid = false;
            knop.addEventListener("click", function () {
                if (metGeluid && !video.paused) {
                    video.pause();
                    return;
                }
                metGeluid = true;
                video.muted = false;
                video.loop = false;
                video.currentTime = 0;
                var start = video.play();
                if (start && start.catch) start.catch(function () {});
                knop.classList.add("welkom-bolletje--geluid");
            });
            video.addEventListener("ended", function () {
                metGeluid = false;
                video.muted = true;
                video.loop = true;
                knop.classList.remove("welkom-bolletje--geluid");
                if (!stil) video.play();
            });
        })(knoppen[i]);
    }
})();
