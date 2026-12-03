(function () {
  var root = document.getElementById('pay-root');
  if (!root) { return; }
  var token = (document.querySelector('meta[name=csrf-token]') || {}).content;
  var btn = document.getElementById('pay-btn');
  var err = document.getElementById('pay-error');
  var d = root.dataset;

  function showError(msg) { err.textContent = msg; err.hidden = false; btn.disabled = false; }

  btn.addEventListener('click', function () {
    if (typeof Razorpay === 'undefined') {
      showError('The payment window could not load. Check your connection or ad blocker, then refresh this page.');
      return;
    }
    err.hidden = true;
    btn.disabled = true;
    var rzp = new Razorpay({
      key: d.key,
      order_id: d.orderId,
      amount: d.amount,
      currency: 'INR',
      name: 'D.Ram',
      description: 'Order ' + d.orderNumber,
      prefill: { name: d.name, email: d.email, contact: d.phone },
      theme: { color: '#1E2A5E' },
      modal: { ondismiss: function () { btn.disabled = false; } },
      // The handler only forwards the result; the SERVER decides whether the payment is genuine.
      handler: function (resp) {
        fetch(d.verifyUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
          body: JSON.stringify({
            order_number: d.orderNumber,
            razorpay_order_id: resp.razorpay_order_id,
            razorpay_payment_id: resp.razorpay_payment_id,
            razorpay_signature: resp.razorpay_signature
          })
        }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
          .then(function (res) {
            if (res.ok && res.body.redirect) { window.location.href = res.body.redirect; }
            else { showError('We could not verify your payment. If money left your account, contact us with order ' + d.orderNumber + '.'); }
          }).catch(function () { showError('Network problem while confirming. Please do not pay again; contact us with order ' + d.orderNumber + '.'); });
      }
    });
    rzp.on('payment.failed', function (resp) {
      showError((resp.error && resp.error.description) || 'Payment failed. You can try again.');
    });
    rzp.open();
  });
})();
