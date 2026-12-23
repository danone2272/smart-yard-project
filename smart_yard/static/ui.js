/* Кнопка «показать пароль» у всех полей пароля (вход, регистрация, смена пароля, админ). */
(function () {
  document.querySelectorAll('input[type=password]').forEach(function (inp) {
    if (inp.parentNode.classList && inp.parentNode.classList.contains('pwwrap')) return;
    var wrap = document.createElement('span'); wrap.className = 'pwwrap';
    inp.parentNode.insertBefore(wrap, inp); wrap.appendChild(inp);
    var b = document.createElement('button'); b.type = 'button'; b.className = 'pwtoggle'; b.textContent = '\uD83D\uDC41';
    function label(show) { var t = show ? 'Скрыть пароль' : 'Показать пароль'; b.title = t; b.setAttribute('aria-label', t); }
    label(false);
    b.addEventListener('click', function () {
      var show = inp.type === 'password'; inp.type = show ? 'text' : 'password';
      b.textContent = show ? '\uD83D\uDE48' : '\uD83D\uDC41'; label(show); inp.focus();
    });
    wrap.appendChild(b);
  });
})();
