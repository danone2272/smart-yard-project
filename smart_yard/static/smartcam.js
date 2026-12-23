/* Имитация видео для демонстрационного режима «Умного дома».
   Это НЕ реальная трансляция и НЕ запись: сцена рисуется программой, на каждом кадре есть метка «ДЕМО». */
window.SmartCam = (function () {
  function rng(seed) { var s = seed >>> 0; return function () { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function fmt(sec) { sec = Math.floor(sec) % 86400; return pad(Math.floor(sec / 3600)) + ':' + pad(Math.floor(sec / 60) % 60) + ':' + pad(sec % 60); }
  function nowSec() { var d = new Date(); return d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds(); }

  function mount(canvas, o) {
    o = o || {}; var ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    var st = { dead: false, mode: o.mode || 'live', t: o.time != null ? o.time : nowSec(), speed: 1, playing: true, offline: !!o.offline, tick: null, last: performance.now() };
    var r = rng(o.seed || 1), objs = [];
    for (var i = 0; i < (o.objects || 5); i++) objs.push({ off: r(), v: 18 + r() * 40, y: 0.62 + r() * 0.28, car: r() > 0.45, c: Math.floor(r() * 360), dir: r() > 0.5 ? 1 : -1 });
    function daylight(sec) { var h = sec / 3600; return Math.max(0.12, Math.min(1, Math.sin((h - 6) / 12 * Math.PI) * 1.2)); }
    function draw() {
      var t = st.t, L = daylight(t);
      if (st.offline) {
        ctx.fillStyle = '#111'; ctx.fillRect(0, 0, W, H); ctx.fillStyle = '#888'; ctx.font = (H / 14) + 'px sans-serif'; ctx.textAlign = 'center';
        ctx.fillText('Камера не в сети (демо-состояние)', W / 2, H / 2); wm(); return;
      }
      var g = ctx.createLinearGradient(0, 0, 0, H * 0.55); g.addColorStop(0, 'hsl(210,45%,' + (12 + 55 * L) + '%)'); g.addColorStop(1, 'hsl(200,30%,' + (10 + 60 * L) + '%)');
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H * 0.55);
      ctx.fillStyle = 'hsl(120,12%,' + (10 + 25 * L) + '%)'; ctx.fillRect(0, H * 0.55, W, H * 0.45);
      ctx.fillStyle = 'hsl(220,8%,' + (14 + 22 * L) + '%)'; ctx.fillRect(0, H * 0.6, W, H * 0.3);                       // дорога / двор
      var br = rng((o.seed || 1) * 7); for (var b = 0; b < 4; b++) { var bx = b * W / 4, bh = H * (0.25 + br() * 0.25);                // дома
        ctx.fillStyle = 'hsl(30,12%,' + (16 + 26 * L) + '%)'; ctx.fillRect(bx + 6, H * 0.55 - bh, W / 4 - 12, bh);
        for (var wy = 0; wy < 4; wy++) for (var wx = 0; wx < 4; wx++) { ctx.fillStyle = (L < 0.5 && br() > 0.45) ? '#ffd86b' : 'hsl(205,25%,' + (22 + 30 * L) + '%)'; ctx.fillRect(bx + 18 + wx * (W / 16 - 2), H * 0.55 - bh + 10 + wy * (bh / 5), W / 22, bh / 9); } }
      objs.forEach(function (ob) {
        var span = W + 120, x = ((ob.off * span + ob.v * t * ob.dir) % span + span) % span - 60, y = H * ob.y;
        if (ob.car) { ctx.fillStyle = 'hsl(' + ob.c + ',55%,' + (30 + 25 * L) + '%)'; ctx.fillRect(x - 24, y - 12, 48, 16); ctx.fillRect(x - 14, y - 22, 28, 12); ctx.fillStyle = '#111'; ctx.beginPath(); ctx.arc(x - 14, y + 4, 5, 0, 7); ctx.arc(x + 14, y + 4, 5, 0, 7); ctx.fill(); }
        else { ctx.fillStyle = 'hsl(' + ob.c + ',40%,' + (25 + 30 * L) + '%)'; ctx.fillRect(x - 4, y - 24, 8, 18); ctx.beginPath(); ctx.arc(x, y - 29, 5, 0, 7); ctx.fill(); }
      });
      if (o.visitor) {                                                                                                           // посетитель у двери домофона
        var bob = Math.sin(t * 3) * 3; ctx.fillStyle = 'hsl(' + ((o.seed || 1) * 37 % 360) + ',45%,45%)'; ctx.fillRect(W / 2 - 22, H * 0.5 + bob, 44, 70); ctx.fillStyle = '#e8c39e'; ctx.beginPath(); ctx.arc(W / 2, H * 0.45 + bob, 18, 0, 7); ctx.fill();
      }
      if (L < 0.35) { ctx.fillStyle = 'rgba(0,0,30,' + (0.35 - L) + ')'; ctx.fillRect(0, 0, W, H); }
      wm();
    }
    function wm() {
      ctx.save(); ctx.globalAlpha = 0.18; ctx.fillStyle = '#fff'; ctx.font = 'bold ' + (H / 9) + 'px sans-serif'; ctx.textAlign = 'center'; ctx.translate(W / 2, H / 2); ctx.rotate(-0.25); ctx.fillText('ДЕМО', 0, 0); ctx.restore();
      ctx.fillStyle = 'rgba(0,0,0,.55)'; ctx.fillRect(0, 0, W, H / 10); ctx.fillRect(0, H - H / 10, W, H / 10);
      ctx.fillStyle = '#fff'; ctx.font = (H / 22) + 'px sans-serif'; ctx.textAlign = 'left'; ctx.fillText((o.name || 'Камера') + ' · ДЕМО: симуляция, не реальное видео', 10, H / 14);
      ctx.textAlign = 'right'; ctx.fillText(fmt(st.t), W - 10, H - H / 36); ctx.textAlign = 'left';
      ctx.fillStyle = st.mode === 'live' ? '#ff4d4d' : '#ffd24d'; ctx.fillText(st.mode === 'live' ? '● LIVE (имитация)' : '▶ АРХИВ (имитация) ×' + st.speed, 10, H - H / 36);
    }
    function loop(now) {
      var dt = (now - st.last) / 1000; st.last = now;
      if (st.mode === 'live') st.t = nowSec(); else if (st.playing) st.t = (st.t + dt * st.speed + 86400) % 86400;
      if (st.dead) return; draw(); if (st.tick) st.tick(st.t); requestAnimationFrame(loop);
    }
    if (o.static) { draw(); return { setMode: function () {}, setTime: function () {}, setSpeed: function () {}, play: function () {}, pause: function () {}, isPlaying: function () { return false; }, time: function () { return st.t; }, onTick: function () {}, fmt: fmt }; }
    requestAnimationFrame(loop);
    return {
      setMode: function (m) { st.mode = m; if (m === 'live') st.t = nowSec(); }, setTime: function (s) { st.t = ((s % 86400) + 86400) % 86400; },
      setSpeed: function (x) { st.speed = x; }, play: function () { st.playing = true; }, pause: function () { st.playing = false; },
      isPlaying: function () { return st.playing; }, time: function () { return st.t; }, onTick: function (f) { st.tick = f; }, fmt: fmt, destroy: function () { st.dead = true; }
    };
  }
  return { mount: mount, fmt: fmt };
})();
