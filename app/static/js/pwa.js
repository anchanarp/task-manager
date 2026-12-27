/* Registers the Flow Service Worker from a CSP-safe external script. */
(function () {
  "use strict";
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {
        /* Fail silently in unsupported/private browsing contexts */
      });
    });
  }
})();
