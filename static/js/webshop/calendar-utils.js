/**
 * Calendar Utilities — shared pure functions for date/calendar logic.
 *
 * Used by: checkout, landing page, date picker.
 * No Alpine, no DOM, no fetch — pure data transforms.
 * Paginataal (49T030): "Gesloten" en "Extra open" uit de JS-catalogus; zonder catalogus NL.
 */
window.CalendarUtils = (function () {
  'use strict';

  var dj = window.django || {};
  function gettext(t) { return typeof dj.gettext === 'function' ? dj.gettext(t) : t; }
  function pgettext(c, t) { return typeof dj.pgettext === 'function' ? dj.pgettext(c, t) : t; }

  var MONTH_NAMES = [
    'januari','februari','maart','april','mei','juni',
    'juli','augustus','september','oktober','november','december'
  ];

  var DAY_NAMES_SHORT = ['zo','ma','di','wo','do','vr','za'];
  var DAY_NAMES_LONG  = ['zondag','maandag','dinsdag','woensdag','donderdag','vrijdag','zaterdag'];

  /**
   * Build an array of day-objects for rendering a calendar grid.
   *
   * @param {number} year
   * @param {number} month  0-based (JS convention)
   * @param {string[]} availableDates  Array of 'YYYY-MM-DD' strings
   * @param {string} [selectedDate]  Currently selected 'YYYY-MM-DD'
   * @param {Array<{date:string, reason?:string, vol?:boolean}>|string[]} [closedDates]  Gesloten dagen (sluitingen)
   * @returns {Array<{day:number, dateStr?:string, isAvailable:boolean, isSelected:boolean, isToday:boolean, isClosed:boolean, closedReason:string, isVol:boolean, isMandjeVol?:boolean, empty:boolean}>}
   */
  function buildCalendarMonth(year, month, availableDates, selectedDate, closedDates) {
    var days = [];
    var firstDay = new Date(year, month, 1);
    var lastDay = new Date(year, month + 1, 0);
    var offset = (firstDay.getDay() + 6) % 7; // Monday-first offset
    var prevLastDay = new Date(year, month, 0).getDate();

    // Extra open dag (docs/features/extra-openingsdag.md): het datum-item van de
    // API draagt zijn tijden in `extra_open`. Platte strings kennen geen extra dag.
    var availSet = {};
    var extraMap = {};
    for (var a = 0; a < availableDates.length; a++) {
      var aItem = availableDates[a];
      var key = typeof aItem === 'string' ? aItem : aItem.date;
      availSet[key] = true;
      if (typeof aItem !== 'string' && aItem.extra_open) extraMap[key] = aItem.extra_open;
    }

    // Gesloten dagen (sluitingen): date -> reden. Strings of {date, reason}-objecten.
    // Een volle dag (tijdsblok of boeking) heeft het expliciete veld `vol`.
    var closedMap = {};
    var volMap = {};
    var mandjeVolMap = {};  // vol voor dit mandje (cart-availability.js markeerVolleDagen)
    if (closedDates) {
      for (var c = 0; c < closedDates.length; c++) {
        var cItem = closedDates[c];
        if (typeof cItem === 'string') {
          closedMap[cItem] = pgettext('dag', 'Gesloten');
        } else {
          closedMap[cItem.date] = cItem.reason || pgettext('dag', 'Gesloten');
          if (cItem.vol === true) volMap[cItem.date] = true;
          if (cItem.mandje_vol === true) mandjeVolMap[cItem.date] = true;
        }
      }
    }

    // Leading days (previous month overflow)
    var prevMonth = month === 0 ? 11 : month - 1;
    var prevYear = month === 0 ? year - 1 : year;
    for (var i = 0; i < offset; i++) {
      var pDay = prevLastDay - offset + 1 + i;
      var pDateStr = _toDateStr(prevYear, prevMonth + 1, pDay);
      days.push({ day: pDay, dateStr: pDateStr, isAvailable: !!availSet[pDateStr], isSelected: pDateStr === selectedDate, isToday: false, isClosed: !!closedMap[pDateStr], closedReason: closedMap[pDateStr] || '', isVol: !!volMap[pDateStr], empty: true });
    }

    var now = new Date();
    var todayStr = _toDateStr(now.getFullYear(), now.getMonth() + 1, now.getDate());

    for (var d = 1; d <= lastDay.getDate(); d++) {
      var dateStr = _toDateStr(year, month + 1, d);
      days.push({
        day: d,
        dateStr: dateStr,
        isAvailable: !!availSet[dateStr],
        isSelected: dateStr === selectedDate,
        isToday: dateStr === todayStr,
        isClosed: !!closedMap[dateStr],
        closedReason: closedMap[dateStr] || '',
        isVol: !!volMap[dateStr],
        isMandjeVol: !!mandjeVolMap[dateStr],
        isExtra: !!extraMap[dateStr] && !closedMap[dateStr],
        extraTitle: extraMap[dateStr] ? extraOpenTitle(extraMap[dateStr]) : '',
        empty: false
      });
    }

    // Trailing days (next month overflow)
    var trailing = (7 - (days.length % 7)) % 7;
    var nextMonth = month === 11 ? 0 : month + 1;
    var nextYear = month === 11 ? year + 1 : year;
    for (var t = 0; t < trailing; t++) {
      var tDay = t + 1;
      var tDateStr = _toDateStr(nextYear, nextMonth + 1, tDay);
      days.push({ day: tDay, dateStr: tDateStr, isAvailable: !!availSet[tDateStr], isSelected: tDateStr === selectedDate, isToday: false, isClosed: !!closedMap[tDateStr], closedReason: closedMap[tDateStr] || '', isVol: !!volMap[tDateStr], empty: true });
    }

    return days;
  }

  /**
   * Tekst bij een extra open dag, voor title en schermlezer.
   * @param {{from:string, until:string}} hours
   * @returns {string}  "Extra open: 08:00-13:00"
   */
  function extraOpenTitle(hours) {
    return gettext('Extra open: %(van)s-%(tot)s').replace('%(van)s', hours.from).replace('%(tot)s', hours.until);
  }

  /**
   * Check if a date string is in the available dates list.
   */
  function isDateAvailable(dateStr, availableDates) {
    for (var i = 0; i < availableDates.length; i++) {
      var d = typeof availableDates[i] === 'string' ? availableDates[i] : availableDates[i].date;
      if (d === dateStr) return true;
    }
    return false;
  }

  /**
   * Format a date string as a human-readable Dutch label.
   * "Za 29 maart" / "Wo 1 april"
   *
   * @param {string} dateStr  'YYYY-MM-DD'
   * @returns {string}
   */
  function formatDateLabel(dateStr) {
    var parts = dateStr.split('-');
    var dt = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
    var dayName = DAY_NAMES_SHORT[dt.getDay()];
    var capitalDay = dayName.charAt(0).toUpperCase() + dayName.slice(1);
    return capitalDay + ' ' + dt.getDate() + ' ' + MONTH_NAMES[dt.getMonth()];
  }

  /**
   * Get the next available date, optionally preferring a specific weekday.
   *
   * @param {string[]} availableDates  Array of 'YYYY-MM-DD' or {date:'YYYY-MM-DD'} objects
   * @param {number} [preferredWeekday]  JS getDay() value (0=Sun, 6=Sat). Optional.
   * @returns {string|null}  'YYYY-MM-DD' or null
   */
  function getNextAvailableDate(availableDates, preferredWeekday) {
    if (!availableDates || availableDates.length === 0) return null;

    var dates = availableDates.map(function (d) {
      return typeof d === 'string' ? d : d.date;
    }).sort();

    if (typeof preferredWeekday === 'number') {
      for (var i = 0; i < dates.length; i++) {
        var p = dates[i].split('-');
        var dt = new Date(parseInt(p[0]), parseInt(p[1]) - 1, parseInt(p[2]));
        if (dt.getDay() === preferredWeekday) return dates[i];
      }
    }

    return dates[0];
  }

  /**
   * Get the calendar title for a month.
   * @param {number} month  0-based
   * @param {number} year
   * @returns {string}  e.g. "maart 2026"
   */
  function calendarTitle(month, year) {
    // Losse kop: in een andere taal met hoofdletter ("Octobre 2026"); NL ongewijzigd.
    var vreemd = _datumInTaal(new Date(year, month, 1), { month: 'long', year: 'numeric' });
    return vreemd ? vreemd.charAt(0).toUpperCase() + vreemd.slice(1) : MONTH_NAMES[month] + ' ' + year;
  }

  // Paginataal (49T001). NL blijft woordelijk de vaste namen hierboven; een andere taal via
  // Intl (Safari 14 kent weekday/day/month/year). Zonder Intl of bij een fout: '' (NL-terugval).
  function _paginaTaal() {
    return (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
  }

  function _datumInTaal(dt, opties) {
    var taal = _paginaTaal();
    if (taal.indexOf('nl') === 0 || !window.Intl) return '';
    try {
      return dt.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, opties);
    } catch (e) {
      return '';
    }
  }

  /**
   * Als formatDateLabel, maar in de paginataal ("Sat 29 March"); NL exact formatDateLabel.
   * Alleen voor zinnen die zelf al vertaald zijn, anders staat er een vreemde dag in NL.
   * @param {string} dateStr  'YYYY-MM-DD'
   * @param {boolean} [kort]  korte maand ("di 8 apr"-vorm voor de besteldeadline)
   * @returns {string}
   */
  function formatDateLabelTaal(dateStr, kort) {
    var parts = dateStr.split('-');
    var dt = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
    return _datumInTaal(dt, { weekday: 'short', day: 'numeric', month: kort ? 'short' : 'long' }) ||
      formatDateLabel(dateStr);
  }

  var MONTH_NAMES_SHORT = ['jan','feb','mrt','apr','mei','jun','jul','aug','sep','okt','nov','dec'];

  /**
   * Korte datum voor de checkoutsamenvatting (49T008): NL exact "za 4 okt", een andere
   * paginataal via Intl ("Sat 4 Oct", "sam. 4 oct.").
   * @param {string} dateStr  'YYYY-MM-DD'
   * @returns {string}
   */
  function formatKortLabelTaal(dateStr) {
    var parts = dateStr.split('-');
    var dt = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
    return _datumInTaal(dt, { weekday: 'short', day: 'numeric', month: 'short' }) ||
      DAY_NAMES_SHORT[dt.getDay()] + ' ' + dt.getDate() + ' ' + MONTH_NAMES_SHORT[dt.getMonth()];
  }

  // Internal helper
  function _toDateStr(y, m, d) {
    return y + '-' + String(m).padStart(2, '0') + '-' + String(d).padStart(2, '0');
  }

  return {
    buildCalendarMonth: buildCalendarMonth,
    isDateAvailable: isDateAvailable,
    extraOpenTitle: extraOpenTitle,
    formatDateLabel: formatDateLabel,
    formatDateLabelTaal: formatDateLabelTaal,
    formatKortLabelTaal: formatKortLabelTaal,
    getNextAvailableDate: getNextAvailableDate,
    calendarTitle: calendarTitle,
    MONTH_NAMES: MONTH_NAMES,
    DAY_NAMES_SHORT: DAY_NAMES_SHORT,
    DAY_NAMES_LONG: DAY_NAMES_LONG
  };
})();
