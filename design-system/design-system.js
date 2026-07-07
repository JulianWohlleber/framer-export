/* ============================================================
   design_space — Design System (behavior layer)
   Canonical, linkable. Pairs with design-system.css.

   Provides the bespoke cursor (instant dot + trailing ring) and
   hover/press state classes. Auto-initialises on DOMContentLoaded.

   Consumer requirements:
     - <body class="ds"> ... </body>
     - <div id="cur-dot"></div><div id="cur-ring"></div>
     - <link rel="stylesheet" href="design-system.css">
     - <script src="design-system.js" defer></script>

   API: window.DesignSystem.bindHover(el)  — make any element grow the cursor.
   ============================================================ */
(function () {
  'use strict';

  function init() {
    var dot = document.getElementById('cur-dot');
    var ring = document.getElementById('cur-ring');

    /* ── custom cursor ── */
    if (dot && ring) {
      var mx = window.innerWidth / 2, my = window.innerHeight / 2;
      var rx = mx, ry = my;

      document.addEventListener('mousemove', function (e) {
        mx = e.clientX; my = e.clientY;
        dot.style.left = mx + 'px';
        dot.style.top = my + 'px';
      });

      (function tick() {
        rx += (mx - rx) * 0.10;   /* trailing ring — lerp factor 0.10 */
        ry += (my - ry) * 0.10;
        ring.style.left = rx + 'px';
        ring.style.top = ry + 'px';
        requestAnimationFrame(tick);
      })();

      document.addEventListener('mousedown', function () { document.body.classList.add('clk'); });
      document.addEventListener('mouseup', function () { document.body.classList.remove('clk'); });
    }

    /* ── hover targets ── */
    function bindHover(el) {
      if (!el || el.__dsHover) return;
      el.__dsHover = true;
      el.addEventListener('mouseenter', function () { document.body.classList.add('hov'); });
      el.addEventListener('mouseleave', function () { document.body.classList.remove('hov'); });
    }

    var SELECTOR = 'a, button, .ds-btn, .ds-btn-ghost, .ds-check, .ds-select, [data-cursor-hover]';
    document.querySelectorAll(SELECTOR).forEach(bindHover);

    window.DesignSystem = window.DesignSystem || {};
    window.DesignSystem.bindHover = bindHover;
    window.DesignSystem.rebind = function () { document.querySelectorAll(SELECTOR).forEach(bindHover); };
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
