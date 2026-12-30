/* Website-thema: mobiel menu en de schaduw onder de sticky header.
 *
 * Draait op klanttelefoons, dus Safari 14 is de ondergrond: geen optional
 * chaining, geen nullish coalescing, geen moderne Web API's zonder terugval.
 * Overgenomen uit eigen-website/static/js/main.js, teruggebracht tot wat het
 * thema nodig heeft.
 */
(function () {
    "use strict";

    var menuKnop = document.querySelector("[data-nav-toggle]");
    if (menuKnop) {
        menuKnop.addEventListener("click", function () {
            var open = document.body.classList.toggle("nav-open");
            menuKnop.setAttribute("aria-expanded", String(open));
        });

        // Escape sluit het menu: wie het opent met de duim moet er ook weer
        // uit kunnen zonder precies de kruisknop te raken.
        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && document.body.classList.contains("nav-open")) {
                document.body.classList.remove("nav-open");
                menuKnop.setAttribute("aria-expanded", "false");
                menuKnop.focus();
            }
        });
    }

    var header = document.querySelector(".site-header");
    if (header) {
        var zetSchaduw = function () {
            header.classList.toggle("is-scrolled", window.pageYOffset > 10);
        };
        zetSchaduw();
        window.addEventListener("scroll", zetSchaduw, { passive: true });
    }
})();
