(function () {
  var form = document.getElementById('brief-form');
  if (!form) { return; }
  var inr = function (n) { return '₹' + Math.round(n).toLocaleString('en-IN'); };
  var sizeText = { '12x16': '12 × 16 in', '20x30': '20 × 30 in', 'custom': 'custom size' };
  var peopleText = { '1': '1 person', '2-3': '2–3 people', '4+': '4+ people' };

  function val(name) { var el = form.querySelector('[name=' + name + ']:checked'); return el ? el.value : ''; }

  var latest = 0;
  function refresh() {
    var svc = form.querySelector('[name=service]:checked');
    if (!svc) { return; }
    var hasSize = svc.dataset.hasSize === '1';
    document.getElementById('size-group').hidden = !hasSize;
    var size = hasSize ? val('size') : '';
    var people = val('people');
    var qs = new URLSearchParams({ service: svc.value, size: size, people: people });
    var mine = ++latest;
    fetch(form.dataset.estimateUrl + '?' + qs.toString(), { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (q) {
        if (!q || mine !== latest) { return; }  // a newer choice has been made since
        document.getElementById('est-total').textContent = q.estimate === null ? 'On request' : inr(q.estimate);
        document.getElementById('token').textContent = inr(q.token);
        var detail = [];
        if (hasSize) { detail.push('acrylic'); if (sizeText[size]) { detail.push(sizeText[size]); } }
        if (peopleText[people]) { detail.push(peopleText[people]); }
        document.getElementById('summary-title').textContent = svc.dataset.name + (detail.length ? ' · ' + detail.join(', ') : '');
      });
  }
  form.addEventListener('change', function (e) {
    if (e.target.name === 'service' || e.target.name === 'size' || e.target.name === 'people') { refresh(); }
  });

  // Per-size "from" prices on the size buttons (people = 1), straight from the server's pricing rules
  var svc0 = form.querySelector('[name=service][value=physical-painting]');
  if (svc0) {
    ['12x16', '20x30'].forEach(function (key) {
      var qs = new URLSearchParams({ service: 'physical-painting', size: key, people: '1' });
      fetch(form.dataset.estimateUrl + '?' + qs.toString())
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (q) {
          var el = form.querySelector('[data-size-price="' + key + '"]');
          if (q && el && q.estimate !== null) { el.textContent = inr(q.estimate); }
        });
    });
  }

  // Reference photos: preview thumbnails and drag-and-drop
  var input = document.getElementById('photos');
  var thumbs = document.getElementById('thumbs');
  var zone = document.getElementById('dropzone');
  var MAX = 10;
  function render() {
    thumbs.innerHTML = '';
    Array.prototype.slice.call(input.files, 0, MAX).forEach(function (file) {
      if (!/^image\//.test(file.type)) { return; }
      var img = document.createElement('img');
      img.alt = '';
      img.src = URL.createObjectURL(file);
      img.onload = function () { URL.revokeObjectURL(img.src); };
      thumbs.appendChild(img);
    });
  }
  input.addEventListener('change', render);
  ['dragenter', 'dragover'].forEach(function (ev) {
    zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.add('is-over'); });
  });
  ['dragleave', 'drop'].forEach(function (ev) {
    zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.remove('is-over'); });
  });
  zone.addEventListener('drop', function (e) {
    if (e.dataTransfer && e.dataTransfer.files.length) { input.files = e.dataTransfer.files; render(); }
  });
  // The file input is hidden, so make the drop area reachable from the keyboard
  zone.tabIndex = 0;
  zone.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); }
  });
  zone.addEventListener('click', function (e) { if (e.target.tagName !== 'INPUT') { input.click(); e.preventDefault(); } });
})();
