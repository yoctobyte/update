/**
 * weergave.js - remember whether a reader wants the classic layout.
 * Kept in the browser only (no cookie): pages are cached and equal for everyone.
 * Runs in <head>, so a classic reader does not see the new home page first.
 */
(function () {
  'use strict';
  var KEY = 'weergave';
  var script = document.currentScript;
  var classic = script && script.getAttribute('data-classic-home');  // only set on "/"

  try {
    if (classic && !location.search && localStorage.getItem(KEY) === 'klassiek') {
      location.replace(classic);
    }
  } catch (e) {}

  document.addEventListener('click', function (event) {
    var link = event.target.closest && event.target.closest('[data-weergave]');
    if (!link) return;
    try {
      if (link.getAttribute('data-weergave') === 'klassiek') localStorage.setItem(KEY, 'klassiek');
      else localStorage.removeItem(KEY);
    } catch (e) {}
  });
})();
