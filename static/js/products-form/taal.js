// @ts-nocheck
/* Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
 * De namen gettext/ngettext zijn letterlijk, anders vindt de extractie de teksten niet. */

export const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
export const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
export const pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
export const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);

const taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
export const locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[taal] || 'nl-NL';

// Korte weekdagnaam; dagNummer 0 = zondag (2026-11-15 was een zondag).
export function weekdagKort(dagNummer) {
  return new Date(2026, 10, 15 + dagNummer).toLocaleDateString(locale, { weekday: 'short' });
}

// Dag en korte maandnaam, bijvoorbeeld "5 mrt".
export function datumKort(datum) {
  return datum.toLocaleDateString(locale, { day: 'numeric', month: 'short' });
}

// Volledige weekdagnaam (in het Nederlands in kleine letters); dagNummer 0 = zondag.
export function weekdagLang(dagNummer) {
  return new Date(2026, 10, 15 + dagNummer).toLocaleDateString(locale, { weekday: 'long' });
}

// Datum met volledige maandnaam, bijvoorbeeld "5 maart 2026".
export function datumLang(datum) {
  return datum.toLocaleDateString(locale, { day: 'numeric', month: 'long', year: 'numeric' });
}
