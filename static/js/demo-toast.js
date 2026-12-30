/**
 * Demo 403 interceptor — shows a toast when the demo middleware blocks a write.
 *
 * Wraps window.fetch to detect 403 responses with a JSON detail message
 * and surfaces them via the existing toast notification system.
 */
(function () {
  var _origFetch = window.fetch;
  window.fetch = function () {
    return _origFetch.apply(this, arguments).then(function (response) {
      if (response.status === 403) {
        response
          .clone()
          .json()
          .then(function (data) {
            if (data && data.detail) {
              showToast('warning', data.detail);
            }
          })
          .catch(function () {
            // Not JSON — ignore
          });
      }
      return response;
    });
  };
})();
