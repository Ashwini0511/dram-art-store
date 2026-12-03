(function () {
  var form = document.getElementById('checkout-form');
  if (!form) { return; }
  var inr = function (n) { return '₹' + Math.round(n).toLocaleString('en-IN'); };

  function setText(key, text) {
    document.querySelectorAll('[data-total-text="' + key + '"]').forEach(function (el) { el.textContent = text; });
  }

  var latest = 0;
  function recalc() {
    var mine = ++latest;
    var delivery = (form.querySelector('[name=delivery_method]:checked') || {}).value || 'courier';
    var gift = form.querySelector('[name=gift_wrap]');
    var qs = new URLSearchParams({ delivery: delivery, gift_wrap: gift && gift.checked ? '1' : '0' });
    fetch(form.dataset.totalsUrl + '?' + qs.toString(), { headers: { 'Accept': 'application/json' } })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (t) {
        if (!t || mine !== latest) { return; }  // a newer choice has been made since
        setText('shipping', t.shipping > 0 ? inr(t.shipping) : 'Free');
        setText('discount', inr(t.discount));
        setText('gift_wrap', inr(t.gift_wrap));
        setText('gst_included', inr(t.gst_included));
        setText('total', inr(t.total));
        document.querySelectorAll('[data-row=discount]').forEach(function (el) { el.hidden = !(t.discount > 0); });
        document.querySelectorAll('[data-row=gift_wrap]').forEach(function (el) { el.hidden = !(t.gift_wrap > 0); });
      });
  }

  // Applying a coupon reloads the page: keep what has been typed so far
  var KEY = 'dram-checkout-draft';
  var coupon = document.querySelector('.summary-card--bag .coupon');
  if (coupon) {
    coupon.addEventListener('submit', function () {
      var draft = {};
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.type === 'hidden' || el.type === 'submit') { return; }
        if (el.type === 'radio') { if (el.checked) { draft[el.name] = el.value; } }
        else { draft[el.name] = el.type === 'checkbox' ? el.checked : el.value; }
      });
      try { sessionStorage.setItem(KEY, JSON.stringify(draft)); } catch (e) { /* storage blocked */ }
    });
  }
  try {
    var saved = JSON.parse(sessionStorage.getItem(KEY) || 'null');
    sessionStorage.removeItem(KEY);
    if (saved) {
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!(el.name in saved)) { return; }
        if (el.type === 'radio') { el.checked = el.value === saved[el.name]; }
        else if (el.type === 'checkbox') { el.checked = saved[el.name]; }
        else { el.value = saved[el.name]; }
      });
      document.getElementById('method-label').textContent = saved.payment_method || 'UPI';
      recalc();
    }
  } catch (e) { /* storage blocked or unreadable: the page still works */ }

  form.addEventListener('change', function (e) {
    if (e.target.name === 'delivery_method' || e.target.name === 'gift_wrap') { recalc(); }
    if (e.target.name === 'payment_method') { document.getElementById('method-label').textContent = e.target.value; }
  });
})();
