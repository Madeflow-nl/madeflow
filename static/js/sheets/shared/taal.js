// @ts-nocheck
/* Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
 * De namen gettext/ngettext zijn letterlijk, anders vindt de extractie de teksten niet. */

export const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
export const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
export const pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
export const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
