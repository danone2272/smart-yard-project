/* Защита от подделки запросов: добавляет токен сессии во все POST-формы; для fetch используйте window.CSRF. */
(function () {
  var m = document.querySelector('meta[name=csrf-token]'); if (!m) return;
  window.CSRF = m.content;
  document.querySelectorAll('form').forEach(function (f) {
    if ((f.getAttribute('method') || '').toLowerCase() !== 'post') return;
    if (f.querySelector('input[name=csrf_token]')) return;
    var i = document.createElement('input'); i.type = 'hidden'; i.name = 'csrf_token'; i.value = window.CSRF; f.appendChild(i);
  });
})();
