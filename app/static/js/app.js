(function () {
  var toggle = document.querySelector('.nav-toggle');
  var nav = document.getElementById('site-nav');
  if (toggle && nav) {
    toggle.addEventListener('click', function () {
      var open = nav.classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // Product gallery: swap the main image when a thumbnail is clicked
  var main = document.getElementById('pdp-main-image');
  document.querySelectorAll('[data-thumb]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var img = btn.querySelector('img');
      if (main && img) { main.src = img.src; }
      document.querySelectorAll('[data-thumb]').forEach(function (b) { b.classList.remove('is-active'); });
      btn.classList.add('is-active');
    });
  });

})();

(function () {
  // Shop filters: submit as soon as something changes
  var form = document.querySelector('form[data-autosubmit]');
  if (form) {
    var timer;
    var submitSoon = function (delay) { clearTimeout(timer); timer = setTimeout(function () { form.submit(); }, delay); };
    form.addEventListener('change', function (e) {
      if (e.target.type === 'range') { return; }  // ranges submit on release (below)
      submitSoon(60);
    });
    var search = form.querySelector('[data-debounce]');
    if (search) {
      search.addEventListener('input', function () {
        try { sessionStorage.setItem('dram-search', '1'); } catch (e) { /* storage blocked */ }
        submitSoon(500);
      });
      // Keep typing after the page reloads with results, and honour the header's search icon
      var refocus = window.location.hash === '#search';
      try {
        refocus = refocus || sessionStorage.getItem('dram-search') === '1';
        sessionStorage.removeItem('dram-search');
      } catch (e) { /* storage blocked */ }
      if (refocus) {
        search.focus();
        var end = search.value.length;
        search.setSelectionRange(end, end);
      }
    }

    var range = form.querySelector('.dual-range');
    if (range) {
      var lo = +range.dataset.min, hi = +range.dataset.max;
      var minI = range.querySelector('[name=price_min]'), maxI = range.querySelector('[name=price_max]');
      var fill = range.querySelector('.dual-range__track i');
      var fmt = function (n) { return '\u20b9' + Number(n).toLocaleString('en-IN'); };
      var paint = function () {
        var a = +minI.value, b = +maxI.value;
        if (a > b) { if (this === minI) { minI.value = b; a = b; } else { maxI.value = a; b = a; } }
        var span = Math.max(hi - lo, 1);
        fill.style.left = ((a - lo) / span * 100) + '%';
        fill.style.right = (100 - (b - lo) / span * 100) + '%';
        form.querySelector('[data-price-label=min]').textContent = fmt(a);
        form.querySelector('[data-price-label=max]').textContent = fmt(b);
      };
      [minI, maxI].forEach(function (el) {
        el.addEventListener('input', paint);
        el.addEventListener('change', function () { submitSoon(60); });
      });
      paint();
    }
  }

  // Wishlist hearts: toggle without leaving the page
  var token = (document.querySelector('meta[name=csrf-token]') || {}).content;
  document.querySelectorAll('[data-wishlist]').forEach(function (btn) {
    btn.addEventListener('click', function (e) {
      e.preventDefault();
      if (btn.dataset.busy) { return; }
      btn.dataset.busy = '1';
      fetch('/shop/wishlist/' + btn.dataset.wishlist + '/toggle', {
        method: 'POST',
        headers: { 'X-CSRFToken': token, 'X-Requested-With': 'fetch', 'Accept': 'application/json' }
      }).then(function (r) { return r.ok ? r.json() : Promise.reject(r); })
        .then(function (data) {
          btn.classList.toggle('is-on', data.saved);
          btn.setAttribute('aria-pressed', data.saved ? 'true' : 'false');
          delete btn.dataset.busy;
        }).catch(function () { window.location.href = '/shop/wishlist'; });
    });
  });
})();

(function () {
  // Overlay for enlarged artwork and videos
  function openViewer(content, caption, opener) {
    var box = document.createElement('dialog');
    box.className = 'viewer';
    box.setAttribute('aria-label', caption);
    var close = document.createElement('button');
    close.type = 'button';
    close.className = 'viewer__close';
    close.setAttribute('aria-label', 'Close');
    close.textContent = '\u00d7';
    var text = document.createElement('p');
    text.className = 'viewer__caption';
    text.textContent = caption;
    box.appendChild(close);
    if (content) { box.appendChild(content); }
    box.appendChild(text);
    close.addEventListener('click', function () { box.close(); });
    box.addEventListener('click', function (e) { if (e.target === box) { box.close(); } });
    box.addEventListener('close', function () { box.remove(); opener.focus(); });
    document.body.appendChild(box);
    box.showModal();
  }

  function activate(el, handler) {
    el.addEventListener('click', handler);
    if (el.tagName === 'BUTTON') { return; }
    el.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); handler(); }
    });
  }

  document.querySelectorAll('[data-video]').forEach(function (el) {
    activate(el, function () {
      if (!el.dataset.video) { openViewer(null, 'Ram hasn\u2019t added a video for this piece yet.', el); return; }
      var video = document.createElement('video');
      video.src = el.dataset.video;
      video.controls = true;
      video.autoplay = true;
      video.playsInline = true;
      openViewer(video, 'The story behind it', el);
    });
  });

  // Portfolio: click any piece to see it larger
  document.querySelectorAll('.work__img').forEach(function (el) {
    var img = el.querySelector('img');
    var work = el.closest('.work');
    var title = (work.querySelector('figcaption strong') || {}).textContent || 'Artwork';
    el.setAttribute('role', 'button');
    el.setAttribute('tabindex', '0');
    el.setAttribute('aria-label', 'View ' + title + ' larger');
    activate(el, function () {
      var large = document.createElement('img');
      large.src = img.src;
      large.alt = title;
      openViewer(large, title, el);
    });
  });
})();

(function () {
  // Small screens: the filter groups fold away so paintings are visible straight away
  var toggle = document.querySelector('.filters-toggle');
  var filters = document.getElementById('filter-form');
  var small = window.matchMedia('(max-width: 960px)');
  if (toggle && filters) {
    var KEY = 'dram-filters-open';
    var open = false;
    try { open = sessionStorage.getItem(KEY) === '1'; } catch (e) { /* storage blocked */ }
    var apply = function () {
      toggle.hidden = !small.matches;
      filters.classList.toggle('is-collapsed', small.matches && !open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    };
    toggle.addEventListener('click', function () {
      open = !open;
      try { sessionStorage.setItem(KEY, open ? '1' : '0'); } catch (e) { /* storage blocked */ }
      apply();
    });
    small.addEventListener('change', apply);
    apply();
  }

  // Menu: close with Escape, a tap outside, or when the window grows back to desktop
  var nav = document.getElementById('site-nav');
  var button = document.querySelector('.nav-toggle');
  if (nav && button) {
    var close = function () { nav.classList.remove('is-open'); button.setAttribute('aria-expanded', 'false'); };
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && nav.classList.contains('is-open')) { close(); button.focus(); }
    });
    document.addEventListener('click', function (e) {
      if (!nav.contains(e.target) && !button.contains(e.target)) { close(); }
    });
    window.matchMedia('(min-width: 1001px)').addEventListener('change', function (e) { if (e.matches) { close(); } });
  }
})();

(function () {
  // A double click must not send the same form twice (two messages, two orders)
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (e.defaultPrevented || form.method !== 'post') { return; }
    if (form.dataset.sent) { e.preventDefault(); return; }
    form.dataset.sent = '1';
  });
  window.addEventListener('pageshow', function () {  // back button: let it be sent again
    document.querySelectorAll('form[data-sent]').forEach(function (f) { delete f.dataset.sent; });
  });
})();
