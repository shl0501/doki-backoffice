/* 통합 프로토타입 — 오버레이 / 탭 / 사이드바 그룹 토글 (외부 라이브러리 없음) */
(function () {
  function closeAll() {
    document.querySelectorAll('.is-open').forEach(function (el) {
      if (el.classList.contains('drawer') || el.classList.contains('modal') ||
          el.classList.contains('scrim') || el.classList.contains('dropdown')) {
        el.classList.remove('is-open');
      }
    });
  }

  document.addEventListener('click', function (ev) {
    var opener = ev.target.closest('[data-open]');
    if (opener) {
      ev.preventDefault();
      closeAll();
      var target = document.querySelector(opener.getAttribute('data-open'));
      if (target) target.classList.add('is-open');
      var scrim = document.getElementById('scrim');
      if (scrim) scrim.classList.add('is-open');
      return;
    }
    if (ev.target.closest('[data-close]')) { ev.preventDefault(); closeAll(); return; }

    var tab = ev.target.closest('[data-tab]');
    if (tab) {
      ev.preventDefault();
      var tabs = tab.closest('.tabs');
      tabs.querySelectorAll('[data-tab]').forEach(function (a) { a.classList.remove('active'); });
      tab.classList.add('active');
      var next = tabs.nextElementSibling;
      var box = (next && next.classList.contains('tab-panels')) ? next : tabs.parentNode;
      box.querySelectorAll('.tab-panel').forEach(function (p) { p.classList.remove('is-active'); });
      var panel = document.getElementById(tab.getAttribute('data-tab'));
      if (panel) panel.classList.add('is-active');
      return;
    }

    var group = ev.target.closest('.nav-group');
    if (group) group.classList.toggle('collapsed');
  });

  document.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') closeAll(); });

  var file = (location.pathname.split('/').pop() || 'characters.html');
  document.querySelectorAll('.sidebar .nav a').forEach(function (a) {
    if (a.getAttribute('href') === file) {
      a.classList.add('active');
      var nav = a.closest('.nav');
      var head = nav && nav.previousElementSibling;
      if (head && head.classList.contains('nav-group')) head.classList.remove('collapsed');
    }
  });
  if (file.indexOf('character-') === 0) {
    var ctx = document.getElementById('char-context');
    if (ctx) ctx.classList.add('active');
  }
})();
