import hashlib
import hmac
import io
import json
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest import mock

from flask import g
from flask.testing import FlaskClient

from app import create_app
from app.extensions import db
from app.models import (CartItem, CommissionRequest, Coupon, Order, Painting, Service, User)
from app.services import payments
from config import TestConfig

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ADDRESS = {"email": "buyer@example.com", "phone": "+91 98765 43210", "address": "12 Lane, Wakad",
           "pin_code": "411057", "delivery_method": "courier", "payment_method": "UPI"}


class IsolatedClient(FlaskClient):
    """The tests keep ONE app context open, which Flask reuses for every request, so Flask-Login's cached
    user would leak between clients. Real requests each get their own context; mimic that here."""

    def open(self, *args, **kwargs):
        g.pop("_login_user", None)
        return super().open(*args, **kwargs)


class Base(unittest.TestCase):
    config = TestConfig

    def setUp(self):
        self.app = create_app(self.config)
        self.app.test_client_class = IsolatedClient
        from app.services import throttle
        throttle.clear_all()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.app.test_cli_runner().invoke(args=["seed"])
        self.c = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def painting(self, slug):
        return Painting.query.filter_by(slug=slug).one()

    def register(self, client=None, email="buyer@example.com", name="Buyer One"):
        client = client or self.c
        return client.post("/register", data={"name": name, "email": email, "password": "supersecret1",
                                              "confirm": "supersecret1"}, follow_redirects=True)

    def add(self, slug, client=None, frame="none"):
        client = client or self.c
        return client.post("/cart/add", data={"painting_id": self.painting(slug).id, "frame": frame},
                           follow_redirects=True)

    def checkout(self, client=None, **overrides):
        client = client or self.c
        data = {**ADDRESS, **overrides}
        return client.post("/checkout/", data=data)


class AuthTests(Base):
    def test_register_login_logout(self):
        r = self.register()
        self.assertIn(b"Welcome, Buyer", r.data)
        user = User.query.one()
        self.assertNotEqual(user.password_hash, "supersecret1")
        self.assertTrue(user.check_password("supersecret1"))
        self.c.post("/logout")
        self.assertEqual(self.c.get("/checkout/").status_code, 302)  # protected again
        bad = self.c.post("/login", data={"email": "buyer@example.com", "password": "wrong"})
        self.assertIn(b"don&#39;t match", bad.data)
        ok = self.c.post("/login", data={"email": "BUYER@example.com", "password": "supersecret1"})
        self.assertEqual(ok.status_code, 302)

    def test_register_validation(self):
        r = self.c.post("/register", data={"name": "A", "email": "nope", "password": "short", "confirm": "x"})
        self.assertEqual(User.query.count(), 0)
        self.assertIn(b"field__error", r.data)
        self.register()
        again = self.register(client=self.app.test_client())
        self.assertIn(b"already exists", again.data)
        self.assertEqual(User.query.count(), 1)

    def test_open_redirect_blocked(self):
        self.register()
        self.c.post("/logout")
        r = self.c.post("/login?next=https://evil.example/x",
                        data={"email": "buyer@example.com", "password": "supersecret1"})
        self.assertNotIn("evil.example", r.headers["Location"])
        self.c.post("/logout")
        r = self.c.post("/login?next=//evil.example/x",
                        data={"email": "buyer@example.com", "password": "supersecret1"})
        self.assertNotIn("evil.example", r.headers["Location"])

    def test_protected_routes_redirect_to_login(self):
        for url in ["/checkout/", "/custom/"]:
            r = self.c.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])


class CartTests(Base):
    def test_add_rules(self):
        self.add("shiva-blue-hour")
        self.assertIn(b"1</span>", self.c.get("/").data)  # header count
        r = self.add("temple-study")
        self.assertIn(b"sold", r.data.lower())
        r = self.add("custom-portrait")
        self.assertIn(b"made to order", r.data.lower())
        again = self.add("shiva-blue-hour")  # only one original exists
        self.assertIn(b"Only 1 available", again.data)

    def test_frame_is_validated(self):
        self.c.post("/cart/add", data={"painting_id": self.painting("shiva-blue-hour").id, "frame": "gold-plated"})
        with self.c.session_transaction() as s:
            self.assertEqual(s["cart"][0]["frame"], "none")

    def test_guest_cart_merges_on_login(self):
        self.add("shiva-blue-hour")
        self.register()
        item = CartItem.query.one()
        self.assertEqual((item.painting_id, item.quantity), (self.painting("shiva-blue-hour").id, 1))
        with self.c.session_transaction() as s:
            self.assertNotIn("cart", s)

    def test_sold_item_blocks_checkout(self):
        self.register()
        self.add("shiva-blue-hour")
        p = self.painting("shiva-blue-hour")
        p.stock_quantity = 0
        db.session.commit()
        self.assertIn(b"has been sold", self.c.get("/cart/").data)
        r = self.c.get("/checkout/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/cart", r.headers["Location"])

    def test_remove_and_empty(self):
        self.register()
        self.add("shiva-blue-hour")
        key = f"p{self.painting('shiva-blue-hour').id}:none"
        self.c.post("/cart/remove", data={"key": key})
        self.assertEqual(CartItem.query.count(), 0)
        self.assertIn(b"empty", self.c.get("/cart/").data)


class PricingTests(Base):
    def lines(self, slug, qty=1):
        from app.services import cart
        from decimal import Decimal as D
        p = self.painting(slug)
        return [cart.Line(key="x", kind="painting", qty=qty, unit_price=D(p.price), painting=p)]

    def test_shipping_threshold_gst_and_pickup(self):
        from app.services import pricing
        with self.app.test_request_context():
            cheap = pricing.compute(self.lines("monsoon-ghats"))  # 22000 > 5000 threshold -> free
            self.assertEqual(cheap.shipping, Decimal("0.00"))
            self.app.config["FREE_SHIPPING_THRESHOLD"] = 100000
            t = pricing.compute(self.lines("monsoon-ghats"))
            self.assertEqual(t.shipping, Decimal("250.00"))
            self.assertEqual(t.total, Decimal("22250.00"))
            self.assertEqual(t.gst_included, Decimal("2383.93"))  # 22250 * 0.12 / 1.12
            self.assertEqual(pricing.compute(self.lines("monsoon-ghats"), "pickup").shipping, Decimal("0.00"))
            wrapped = pricing.compute(self.lines("monsoon-ghats"), gift_wrap=True)
            self.assertEqual(wrapped.total, Decimal("22550.00"))

    def test_digital_has_no_shipping_or_gift_wrap(self):
        from app.services import pricing
        with self.app.test_request_context():
            self.app.config["FREE_SHIPPING_THRESHOLD"] = 100000
            t = pricing.compute(self.lines("neon-dusk"), gift_wrap=True)
            self.assertEqual((t.shipping, t.gift_wrap, t.total), (Decimal("0.00"), Decimal("0.00"), Decimal("6000.00")))

    def test_coupon_percent_capped(self):
        from app.services import pricing
        with self.app.test_request_context():
            t = pricing.compute(self.lines("monsoon-ghats"), coupon=Coupon.query.filter_by(code="WELCOME10").one())
            self.assertEqual(t.discount, Decimal("2200.00"))
            self.assertEqual(t.total, Decimal("19800.00"))

    def test_commission_quote(self):
        from app.services import pricing
        svc = Service.query.filter_by(slug="physical-painting").one()
        with self.app.test_request_context():
            self.assertEqual(pricing.commission_quote(svc, "12x16", "1"), (Decimal("25000.00"), Decimal("5000.00")))
            est, token = pricing.commission_quote(svc, "20x30", "2-3")
            self.assertEqual((est, token), (Decimal("65000.00"), Decimal("13000.00")))
            est, token = pricing.commission_quote(svc, "custom", "1")
            self.assertIsNone(est)
            self.assertEqual(token, Decimal("5000.00"))  # max(500, 20% of 25000)


class CommissionTests(Base):
    def brief(self, client=None, photos=None, **over):
        client = client or self.c
        data = {"service": "physical-painting", "idea": "Our family at the Pune ghats at dusk",
                "size": "20x30", "people": "2-3", "whatsapp": "+91 98765 43210", **over}
        if photos is not None:
            data["photos"] = photos
        return client.post("/custom/", data=data, content_type="multipart/form-data", follow_redirects=True)

    def test_brief_creates_draft_in_bag(self):
        self.register()
        r = self.brief(photos=[(io.BytesIO(PNG), "ref.png")])
        self.assertIn(b"in your bag", r.data)
        c = CommissionRequest.query.one()
        self.assertEqual((c.stage, c.token_paid, c.estimated_total, c.token_amount),
                         ("draft", False, Decimal("65000.00"), Decimal("13000.00")))
        self.assertEqual(len(c.images), 1)
        self.assertRegex(c.images[0].path, r"^commissions/[0-9a-f]{32}\.png$")  # random name, not user's

    def test_brief_validation_and_bad_uploads(self):
        self.register()
        self.brief(idea="short")
        self.brief(whatsapp="abc")
        self.brief(service="concept-art")
        self.brief(photos=[(io.BytesIO(b"<?php evil ?>"), "shell.php")])
        self.brief(photos=[(io.BytesIO(b"not really a png"), "fake.png")])
        self.assertEqual(CommissionRequest.query.count(), 0)
        big = io.BytesIO(PNG + b"\x00" * (6 * 1024 * 1024))
        self.brief(photos=[(big, "big.png")])
        self.assertEqual(CommissionRequest.query.count(), 0)

    def test_reference_photos_are_private(self):
        self.register()
        self.brief(photos=[(io.BytesIO(PNG), "ref.png")])
        image_id = CommissionRequest.query.one().images[0].id
        self.assertEqual(self.c.get(f"/custom/file/reference/{image_id}").status_code, 200)
        other = self.app.test_client()
        self.register(client=other, email="other@example.com", name="Other")
        self.assertEqual(other.get(f"/custom/file/reference/{image_id}").status_code, 404)
        anon = self.app.test_client()
        self.assertEqual(anon.get(f"/custom/file/reference/{image_id}").status_code, 302)

    def test_estimate_endpoint(self):
        r = self.c.get("/custom/estimate?service=physical-painting&size=12x16&people=1").get_json()
        self.assertEqual((r["estimate"], r["token"]), (25000.0, 5000.0))
        self.assertEqual(self.c.get("/custom/estimate?service=concept-art").status_code, 404)


class CheckoutTests(Base):
    def setUp(self):
        super().setUp()
        self.register()
        self.add("shiva-blue-hour")

    def test_order_reserves_stock_and_blocks_second_buyer(self):
        r = self.checkout()
        order = Order.query.one()
        self.assertIn(order.order_number, r.headers["Location"])
        self.assertEqual((order.payment_status, order.total_amount), ("pending", Decimal("48000.00")))
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)
        # a second customer can no longer buy the only original
        other = self.app.test_client()
        self.register(client=other, email="two@example.com", name="Two")
        self.assertIn(b"sold", other.post("/cart/add", data={"painting_id": self.painting("shiva-blue-hour").id},
                                          follow_redirects=True).data.lower())

    def test_validation_blocks_order(self):
        r = self.checkout(pin_code="12", address="x")
        self.assertEqual(Order.query.count(), 0)
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)

    def test_mock_success_finalizes_and_clears_bag(self):
        self.checkout()
        order = Order.query.one()
        r = self.c.post(f"/checkout/mock/{order.order_number}/success")
        self.assertIn("/checkout/success/", r.headers["Location"])
        order = db.session.get(Order, order.id)
        self.assertEqual(order.payment_status, "paid")
        self.assertTrue(order.payment_ref.startswith("mock_"))
        self.assertEqual(CartItem.query.count(), 0)
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)
        self.assertIn(b"confirmed", self.c.get(f"/checkout/success/{order.order_number}").data)

    def test_mock_failure_releases_stock_and_keeps_bag(self):
        self.checkout()
        order = Order.query.one()
        self.c.post(f"/checkout/mock/{order.order_number}/failure")
        self.assertEqual(db.session.get(Order, order.id).payment_status, "failed")
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)
        self.assertEqual(CartItem.query.count(), 1)

    def test_new_checkout_replaces_old_pending_order(self):
        self.checkout()
        self.checkout()
        statuses = sorted(o.payment_status for o in Order.query.all())
        self.assertEqual(statuses, ["failed", "pending"])
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)  # reserved once, not twice

    def test_returning_to_bag_releases_own_reservation(self):
        self.checkout()
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)
        self.assertNotIn(b"has been sold", self.c.get("/cart/").data)  # own hold doesn't block me
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)
        self.assertEqual(self.checkout().status_code, 302)  # and I can check out again

    def test_abandoned_pending_orders_expire(self):
        self.checkout()
        order = Order.query.one()
        order.created_at = datetime.utcnow() - timedelta(minutes=45)
        db.session.commit()
        self.app.test_client().get("/shop/")  # any shop request sweeps stale reservations
        self.assertEqual(db.session.get(Order, order.id).payment_status, "failed")
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)

    def test_cancel_releases_stock(self):
        self.checkout()
        order = Order.query.one()
        self.c.post(f"/checkout/cancel/{order.order_number}")
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)

    def test_other_users_cannot_touch_my_order(self):
        self.checkout()
        order = Order.query.one()
        other = self.app.test_client()
        self.register(client=other, email="two@example.com", name="Two")
        self.assertEqual(other.get(f"/checkout/pay/{order.order_number}").status_code, 404)
        self.assertEqual(other.post(f"/checkout/mock/{order.order_number}/success").status_code, 404)
        self.assertEqual(other.get(f"/checkout/success/{order.order_number}").status_code, 404)

    def test_custom_painting_token_flow(self):
        self.c.post("/custom/", data={"service": "physical-painting", "idea": "Family at the ghats at dusk",
                                      "size": "20x30", "people": "2-3", "whatsapp": "+919876543210"})
        self.assertEqual(CommissionRequest.query.count(), 1)
        self.checkout()
        order = Order.query.one()
        self.assertEqual(order.total_amount, Decimal("61000.00"))  # 48000 + 13000 token
        self.c.post(f"/checkout/mock/{order.order_number}/success")
        c = CommissionRequest.query.one()
        self.assertEqual((c.stage, c.token_paid, c.order_id), ("received", True, order.id))

    def test_finalize_is_idempotent(self):
        from app.services import orders
        self.checkout()
        order = Order.query.one()
        orders.finalize_payment(order.id, "pay_1")
        orders.finalize_payment(order.id, "pay_2")
        self.assertEqual(db.session.get(Order, order.id).payment_ref, "pay_1")


class RazorpayTests(Base):
    class RzConfig(TestConfig):
        PAYMENT_MODE = "razorpay"
        RAZORPAY_KEY_ID = "rzp_test_key"
        RAZORPAY_KEY_SECRET = "topsecret"

    config = RzConfig

    def setUp(self):
        super().setUp()
        self.register()
        self.add("shiva-blue-hour")
        with mock.patch.object(payments, "create_gateway_order", return_value="order_TEST123"):
            self.checkout()
        self.order = Order.query.one()

    def sign(self, order_id, payment_id, secret="topsecret"):
        return hmac.new(secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256).hexdigest()

    def verify(self, **over):
        body = {"order_number": self.order.order_number, "razorpay_order_id": "order_TEST123",
                "razorpay_payment_id": "pay_ABC", "razorpay_signature": self.sign("order_TEST123", "pay_ABC"), **over}
        return self.c.post("/checkout/verify", json=body)

    def test_mock_routes_unavailable_in_razorpay_mode(self):
        self.assertEqual(self.c.post(f"/checkout/mock/{self.order.order_number}/success").status_code, 404)

    def test_valid_signature_marks_paid(self):
        r = self.verify()
        self.assertEqual(r.status_code, 200)
        o = db.session.get(Order, self.order.id)
        self.assertEqual((o.payment_status, o.payment_ref, o.gateway_order_id), ("paid", "pay_ABC", "order_TEST123"))

    def test_forged_or_mismatched_signature_rejected(self):
        for over in [{"razorpay_signature": "deadbeef"},
                     {"razorpay_signature": self.sign("order_TEST123", "pay_ABC", secret="wrong")},
                     {"razorpay_payment_id": "pay_OTHER"},  # signature no longer matches
                     {"razorpay_order_id": "order_OTHER", "razorpay_signature": self.sign("order_OTHER", "pay_ABC")},
                     {"razorpay_signature": ""}]:
            self.assertEqual(self.verify(**over).status_code, 400, over)
        self.assertEqual(db.session.get(Order, self.order.id).payment_status, "pending")

    def webhook(self, payload, secret="whsec_test", sign=True):
        raw = json.dumps(payload).encode()
        sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if sign else "bad"
        return self.c.post("/webhooks/razorpay", data=raw, headers={"X-Razorpay-Signature": sig,
                                                                    "Content-Type": "application/json"})

    def payload(self, event="payment.captured", amount=4800000):
        return {"event": event, "payload": {"payment": {"entity": {"id": "pay_WH1", "order_id": "order_TEST123",
                                                                   "amount": amount}}}}

    def test_webhook_marks_paid_when_customer_closed_tab(self):
        self.assertEqual(self.webhook(self.payload()).status_code, 200)
        o = db.session.get(Order, self.order.id)
        self.assertEqual((o.payment_status, o.payment_ref), ("paid", "pay_WH1"))

    def test_webhook_rejects_bad_signature_and_wrong_amount(self):
        self.assertEqual(self.webhook(self.payload(), sign=False).status_code, 400)
        self.assertEqual(self.webhook(self.payload(), secret="other").status_code, 400)
        self.webhook(self.payload(amount=100))
        self.assertEqual(db.session.get(Order, self.order.id).payment_status, "pending")

    def test_webhook_payment_failed_keeps_order_pending_for_retry(self):
        self.webhook(self.payload("payment.failed"))
        self.assertEqual(db.session.get(Order, self.order.id).payment_status, "pending")

    def test_late_payment_on_cancelled_order_restores_it_if_stock_allows(self):
        self.c.post(f"/checkout/cancel/{self.order.order_number}")
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)
        self.webhook(self.payload())
        o = db.session.get(Order, self.order.id)
        self.assertEqual((o.payment_status, o.order_status), ("paid", "placed"))
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)

    def test_late_payment_with_stock_gone_is_flagged_for_refund(self):
        self.c.post(f"/checkout/cancel/{self.order.order_number}")
        p = self.painting("shiva-blue-hour")
        p.stock_quantity = 0  # someone else bought it in between
        db.session.commit()
        self.webhook(self.payload())
        o = db.session.get(Order, self.order.id)
        self.assertEqual((o.payment_status, o.order_status), ("paid", "needs_review"))


class ProductionSafetyTests(unittest.TestCase):
    def test_mock_payments_refused_outside_debug_and_testing(self):
        class Prod(TestConfig):
            TESTING = False
            PAYMENT_MODE = "mock"
        app = create_app(Prod)
        with app.app_context():
            self.assertFalse(payments.mock_enabled())
            with self.assertRaises(payments.PaymentError):
                payments.assert_usable()

    def test_razorpay_without_keys_refused(self):
        class NoKeys(TestConfig):
            PAYMENT_MODE = "razorpay"
        app = create_app(NoKeys)
        with app.app_context():
            with self.assertRaises(payments.PaymentError):
                payments.assert_usable()


if __name__ == "__main__":
    unittest.main()
