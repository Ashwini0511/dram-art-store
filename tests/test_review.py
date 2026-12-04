"""Regression tests for the security, money and robustness fixes, plus a junk-input sweep of every route."""
import hashlib
import hmac
import io
import json
import os
import unittest
from datetime import datetime

from sqlalchemy import text

from app.extensions import db
from app.models import CartItem, CommissionRequest, Order, User
from app.services import orders, payments, throttle
from app.services.art import placeholder_svg
from tests.test_phase_d import PNG, Base
from tests.test_wiring import AdminBase

BRIEF = {"service": "physical-painting", "idea": "Family at the ghats", "size": "20x30", "people": "2-3",
         "whatsapp": "+919876543210"}


class SecurityTests(Base):
    def test_redirects_stay_on_site(self):
        self.register()
        for target in ["////evil.example/x", "//evil.example", "https://evil.example", "/\\evil.example",
                       "http://localhost//evil.example", "javascript:alert(1)"]:
            r = self.c.get("/login", query_string={"next": target})
            self.assertEqual(r.headers["Location"], "/", target)
        r = self.c.get("/login", query_string={"next": "/shop/?type=digital"})
        self.assertEqual(r.headers["Location"], "/shop/?type=digital")

    def test_password_change_ends_other_sessions(self):
        self.register()
        other = self.app.test_client()
        other.post("/login", data={"email": "buyer@example.com", "password": "supersecret1"})
        self.assertEqual(other.get("/account/settings").status_code, 200)
        self.c.post("/account/settings/password", data={
            "current_password": "supersecret1", "new_password": "newsecret99", "confirm": "newsecret99"})
        self.assertEqual(self.c.get("/account/settings").status_code, 200)  # this device stays in
        self.assertEqual(other.get("/account/settings").status_code, 302)

    def test_old_style_session_id_is_ignored(self):
        self.register()
        with self.c.session_transaction() as s:
            s["_user_id"] = str(User.query.one().id)  # id without the password stamp
        self.assertEqual(self.c.get("/account/settings").status_code, 302)

    def test_logout_clears_the_session(self):
        self.register()
        with self.c.session_transaction() as s:
            s["coupon"] = "SECRET"
        self.c.post("/logout")
        with self.c.session_transaction() as s:
            self.assertNotIn("coupon", s)

    def test_headers(self):
        h = self.c.get("/").headers
        self.assertIn("frame-ancestors 'self'", h["Content-Security-Policy"])
        self.assertNotIn("Strict-Transport-Security", h)
        self.assertIn("Strict-Transport-Security", self.c.get("/", base_url="https://localhost").headers)

    def test_public_forms_are_rate_limited(self):
        self.app.config["RATE_LIMITS_ENABLED"] = True
        data = {"name": "A", "email": "a@example.com", "message": "Hello Ram"}
        codes = [self.c.post("/contact", data=data).status_code for _ in range(8)]
        self.assertEqual(codes, [302] * 6 + [429] * 2)
        self.assertEqual(self.c.get("/about").status_code, 200)

    def test_one_ip_cannot_spray_many_accounts(self):
        for i in range(self.app.config["LOGIN_MAX_FAILURES_PER_IP"]):
            self.c.post("/login", data={"email": f"p{i}@example.com", "password": "guess12345"})
        r = self.c.post("/login", data={"email": "fresh@example.com", "password": "guess12345"})
        self.assertEqual(r.status_code, 429)
        throttle.clear_all()

    def test_svg_label_is_always_valid_xml(self):
        from xml.dom import minidom
        for label in ["a" * 38 + "&&", "<script>", "bad\x00\x0bchars", "\"quoted\""]:
            minidom.parseString(placeholder_svg("navy", label))

    def test_signature_check_survives_junk(self):
        self.app.config["RAZORPAY_KEY_SECRET"] = "k"
        self.assertFalse(payments.verify_payment_signature("o", "p", "é"))
        self.assertFalse(payments.verify_payment_signature("o", "p", 5))
        for body in [b"{}", b"[]", b'{"event":"payment.captured","payload":{"payment":{"entity":[]}}}',
                     b'{"event":"payment.captured","payload":{"payment":{"entity":{"order_id":1,"id":2,"amount":null}}}}']:
            sig = hmac.new(b"whsec_test", body, hashlib.sha256).hexdigest()
            r = self.c.post("/webhooks/razorpay", data=body, headers={"X-Razorpay-Signature": sig})
            self.assertEqual(r.status_code, 400, body)

    def test_webhook_rejects_other_currency(self):
        self.register()
        self.add("golden-orbit")
        self.checkout()
        o = Order.query.one()
        body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {
            "order_id": o.gateway_order_id, "id": "pay_1", "amount": int(o.total_amount * 100),
            "currency": "USD"}}}}).encode()
        sig = hmac.new(b"whsec_test", body, hashlib.sha256).hexdigest()
        self.c.post("/webhooks/razorpay", data=body, headers={"X-Razorpay-Signature": sig})
        db.session.expire_all()
        self.assertEqual(Order.query.one().payment_status, "pending")


class MoneyAndStockTests(AdminBase):
    def stock(self, slug="golden-orbit"):
        db.session.expire_all()
        return self.painting(slug).stock_quantity

    def pending(self, slug="golden-orbit"):
        self.register()
        self.add(slug)
        self.checkout()
        return Order.query.one()

    def test_failing_twice_releases_stock_once(self):
        order = self.pending()
        self.assertEqual(order.payment_status, "pending")  # loaded: now another request fails it first
        db.session.execute(text("UPDATE orders SET payment_status='failed' WHERE id=:i"), {"i": order.id})
        self.assertFalse(orders.fail_payment(order))
        self.assertEqual(self.stock(), 0)

    def test_stale_cached_stock_cannot_oversell(self):
        self.register()
        self.add("golden-orbit")
        cached = self.painting("golden-orbit")
        self.assertEqual(cached.stock_quantity, 1)  # now someone else buys the only one
        db.session.execute(text("UPDATE paintings SET stock_quantity=0 WHERE id=:i"), {"i": cached.id})
        self.assertEqual(orders.locked_painting(cached.id).stock_quantity, 0)

    def test_cancelling_unfulfillable_order_invents_no_stock(self):
        order = self.pending()
        orders.fail_payment(order)
        self.painting("golden-orbit").stock_quantity = 0
        db.session.commit()
        orders.finalize_payment(order.id, "late")
        admin = self.admin()
        r = admin.post(f"/admin/orders/{order.id}", data={"order_status": "shipped"}, follow_redirects=True)
        self.assertIn(b"no stock behind it", r.data)
        admin.post(f"/admin/orders/{order.id}", data={"order_status": "cancelled"})
        self.assertEqual(self.stock(), 0)

    def test_normal_cancel_returns_stock_once(self):
        order = self.pending()
        orders.finalize_payment(order.id, "ok")
        admin = self.admin()
        for _ in range(2):
            admin.post(f"/admin/orders/{order.id}", data={"order_status": "cancelled"})
        self.assertEqual(self.stock(), 1)

    def test_remove_custom_painting_after_abandoned_checkout(self):
        self.register()
        self.c.post("/custom/", data=BRIEF)
        self.checkout()
        order = Order.query.one()
        self.c.get("/cart/")
        c = CommissionRequest.query.one()
        self.assertEqual(self.c.post("/cart/remove", data={"key": f"c{c.id}"}).status_code, 302)
        self.assertEqual(c.stage, "discarded")
        self.assertEqual(self.c.get(f"/account/orders/c/{c.id}").status_code, 404)
        orders.finalize_payment(order.id, "late")  # they paid in the old window after all
        self.assertEqual(c.stage, "received")

    def test_unreferenced_draft_is_deleted_with_its_photos(self):
        self.register()
        self.c.post("/custom/", data={**BRIEF, "photos": (io.BytesIO(PNG), "a.png")},
                    content_type="multipart/form-data")
        c = CommissionRequest.query.one()
        path = os.path.join(self.app.config["PRIVATE_UPLOAD_FOLDER"], c.images[0].path)
        self.assertTrue(os.path.exists(path))
        self.c.post("/cart/remove", data={"key": f"c{c.id}"})
        self.assertEqual(CommissionRequest.query.count(), 0)
        self.assertFalse(os.path.exists(path))

    def test_second_payment_for_same_custom_painting_is_flagged(self):
        self.register()
        self.c.post("/custom/", data=BRIEF)
        self.checkout()
        self.checkout()  # replaces the first order
        first, second = Order.query.order_by(Order.id).all()
        orders.finalize_payment(second.id, "p2")
        orders.finalize_payment(first.id, "p1")
        self.assertEqual(first.order_status, "needs_review")
        self.assertEqual(CommissionRequest.query.one().order_id, second.id)

    def test_custom_options_must_be_real(self):
        self.register()
        for bad in [{"size": "999x999"}, {"people": "500"}, {"size": ""}]:
            self.c.post("/custom/", data={**BRIEF, **bad})
        self.assertEqual(CommissionRequest.query.count(), 0)

    def test_free_order_is_refused_cleanly(self):
        from app.models import Coupon
        db.session.add(Coupon(code="ALL", kind="percent", value=100, active=True))
        db.session.commit()
        self.register()
        self.add("neon-dusk")  # digital: no shipping, so the total would be zero
        self.c.post("/cart/coupon", data={"code": "ALL"})
        r = self.c.post("/checkout/", data={"email": "b@example.com", "phone": "+919876543210",
                        "address": "12 Lane, Wakad", "pin_code": "411057", "delivery_method": "courier",
                        "payment_method": "UPI"}, follow_redirects=True)
        self.assertIn("comes to ₹0".encode(), r.data)
        self.assertEqual(Order.query.count(), 0)

    def test_header_bag_count(self):
        self.register()
        self.add("neon-dusk")
        self.add("neon-dusk")
        self.c.post("/custom/", data=BRIEF)
        self.assertEqual(CartItem.query.one().quantity, 2)
        self.assertIn('data-cart-count>3<', self.c.get("/").get_data(as_text=True))


class ToolingTests(Base):
    def test_reseed_refuses_to_destroy_orders(self):
        self.register()
        self.add("golden-orbit")
        self.checkout()
        r = self.app.test_cli_runner().invoke(args=["seed", "--force"])
        self.assertIn("nothing was changed", r.output)
        self.assertEqual(Order.query.count(), 1)

    def test_reseed_works_with_only_bags_and_wishlists(self):
        self.register()
        self.add("golden-orbit")
        r = self.app.test_cli_runner().invoke(args=["seed", "--force"])
        self.assertEqual(r.exit_code, 0, r.output)

    def test_times_are_shown_in_india_time(self):
        local = self.app.jinja_env.filters["local"]
        self.assertEqual(local(datetime(2026, 12, 3, 20, 0)).strftime("%d %H:%M"), "04 01:30")


class EmptyDatabaseTests(Base):
    def test_pages_work_before_any_content_exists(self):
        db.drop_all()
        db.create_all()
        for url in ["/", "/shop/", "/services", "/portfolio", "/journal/", "/about"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.register()
        self.assertEqual(self.c.get("/custom/").status_code, 302)


class RouteSweepTests(AdminBase):
    """No address, with any junk, from anyone, may produce a server error."""
    JUNK = ["0", "1", "999999", "9" * 30, "abc", "..%2F..%2Fconfig.py", "%00"]
    QUERY = {"page": "9" * 30, "price_min": "NaN", "price_max": "Infinity", "q": "'%_\\", "sort": "x",
             "category": "<x>", "next": "////evil", "status": "x", "ratio": "0x0", "label": "&" * 60}
    FORM = {"painting_id": "9" * 30, "key": "c" + "9" * 30, "qty": "-1", "email": "@", "code": "'" * 50,
            "stock": "x", "order_status": "x", "price": "NaN", "body": "\x00", "size": "x", "service": "x",
            "value": "Infinity", "name": " ", "next": "//evil", "delivery_method": "x"}

    def test_every_route(self):
        self.app.config["PROPAGATE_EXCEPTIONS"] = False
        admin = self.admin()
        self.register()
        self.c.post("/custom/", data=BRIEF)
        self.checkout()
        number = Order.query.one().order_number
        clients = {"guest": self.app.test_client(), "customer": self.c, "admin": admin}
        failures, seen = [], 0
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in ("static", "auth.logout"):
                continue
            for value in self.JUNK + [number]:
                url = rule.rule
                for arg in rule.arguments:
                    url = url.replace(f"<int:{arg}>", value if value.isdigit() else "1") \
                             .replace(f"<path:{arg}>", value).replace(f"<{arg}>", value)
                for who, client in clients.items():
                    for method in sorted(rule.methods & {"GET", "POST"}):
                        r = client.open(url, method=method, query_string=self.QUERY,
                                        data=self.FORM if method == "POST" else None)
                        seen += 1
                        if r.status_code >= 500:
                            failures.append(f"{who} {method} {url} {r.status_code}")
                        loc = r.headers.get("Location", "")
                        if loc.startswith(("//", "http://evil", "https://evil")):
                            failures.append(f"{who} {method} {url} redirects to {loc}")
                        r.close()
                if not rule.arguments:
                    break
        self.assertGreater(seen, 400)
        self.assertEqual(sorted(set(failures))[:20], [])


if __name__ == "__main__":
    unittest.main()
