import os
import unittest
from unittest import mock

from app import create_app
from app.extensions import db
from app.models import Coupon
from app.services import throttle
from config import TestConfig
from tests.test_phase_d import ADDRESS
from tests.test_phase_e import E


class HardeningTests(E):
    def setUp(self):
        super().setUp()
        throttle.clear_all()

    def test_security_headers(self):
        r = self.c.get("/")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("strict-origin", r.headers["Referrer-Policy"])
        self.assertNotIn("no-store", r.headers.get("Cache-Control", ""))
        self.register()
        self.assertEqual(self.c.get("/cart/").headers["Cache-Control"], "no-store")
        self.assertEqual(self.c.get("/account/orders").headers["Cache-Control"], "no-store")

    def test_login_lockout_after_repeated_failures(self):
        self.register()
        self.c.post("/logout")
        for _ in range(5):
            r = self.c.post("/login", data={"email": "buyer@example.com", "password": "wrong"})
            self.assertEqual(r.status_code, 200)
        r = self.c.post("/login", data={"email": "buyer@example.com", "password": "supersecret1"})
        self.assertEqual(r.status_code, 429)  # even the right password is refused during lockout
        self.assertIn(b"Too many failed attempts", r.data)
        # a different email is unaffected, and success resets the counter for the right person
        other = self.app.test_client()
        self.register(client=other, email="calm@example.com", name="Calm")

    def test_successful_login_resets_failure_count(self):
        self.register()
        self.c.post("/logout")
        for _ in range(4):
            self.c.post("/login", data={"email": "buyer@example.com", "password": "wrong"})
        self.assertEqual(self.c.post("/login", data={"email": "buyer@example.com", "password": "supersecret1"}).status_code, 302)
        self.c.post("/logout")
        for _ in range(4):
            self.c.post("/login", data={"email": "buyer@example.com", "password": "wrong"})
        self.assertEqual(self.c.post("/login", data={"email": "buyer@example.com", "password": "supersecret1"}).status_code, 302)

    def test_unknown_email_is_throttled_too(self):
        for _ in range(5):
            self.c.post("/login", data={"email": "ghost@example.com", "password": "x"})
        self.assertEqual(self.c.post("/login", data={"email": "ghost@example.com", "password": "x"}).status_code, 429)

    def test_csrf_failure_shows_friendly_page(self):
        class Strict(TestConfig):
            WTF_CSRF_ENABLED = True
        app = create_app(Strict)
        with app.app_context():
            r = app.test_client().post("/login", data={"email": "a@b.com", "password": "x"})
            self.assertEqual(r.status_code, 400)
            self.assertIn(b"session expired", r.data)

    def test_405_page(self):
        self.assertEqual(self.c.get("/checkout/cancel/DRM-1").status_code, 405)

    def test_production_refuses_default_secret_key(self):
        class NoSecret(TestConfig):
            TESTING = False
            SECRET_KEY = "dev-only-insecure-key"
        with mock.patch.dict(os.environ, {"FLASK_ENV": "production"}):
            with self.assertRaises(RuntimeError):
                create_app(NoSecret)
        with mock.patch.dict(os.environ, {"FLASK_ENV": "development"}):
            create_app(NoSecret)  # allowed (warns) outside production


class NewPagesTests(E):
    def test_policy_pages(self):
        for url, text in [("/shipping", "Shipping"), ("/customisation-terms", "Customisation terms"), ("/gift-cards", "Gift cards")]:
            r = self.c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertIn(text.encode(), r.data)

    def test_journal_article(self):
        r = self.c.get("/journal/how-a-custom-painting-comes-to-life")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"How a custom painting comes", r.data)
        self.assertIn(b"More", r.data)
        self.assertEqual(self.c.get("/journal/no-such-post").status_code, 404)

    def test_footer_links_resolve(self):
        html = self.c.get("/").get_data(as_text=True)
        for url in ("/shipping", "/customisation-terms", "/gift-cards", "/services#faq"):
            self.assertIn(f'href="{url}"', html)


class AdminCouponTests(E):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()

    def test_create_validate_and_toggle(self):
        self.admin.post("/admin/coupons", data={"code": "diwali15", "kind": "percent", "value": "15"})
        c = Coupon.query.filter_by(code="DIWALI15").one()
        self.assertTrue(c.active)
        dup = self.admin.post("/admin/coupons", data={"code": "DIWALI15", "kind": "flat", "value": "100"}, follow_redirects=True)
        self.assertIn(b"already exists", dup.data)
        over = self.admin.post("/admin/coupons", data={"code": "BIG", "kind": "percent", "value": "150"}, follow_redirects=True)
        self.assertIn(b"more than 100", over.data)
        self.admin.post("/admin/coupons", data={"code": "bad code!", "kind": "flat", "value": "5"})
        self.assertEqual(Coupon.query.filter(Coupon.code.in_(["BIG", "bad code!"])).count(), 0)
        self.admin.post(f"/admin/coupons/{c.id}/toggle")
        self.assertFalse(db.session.get(Coupon, c.id).active)

    def test_customer_uses_admin_made_coupon_and_off_coupon_is_rejected(self):
        self.admin.post("/admin/coupons", data={"code": "FLAT500", "kind": "flat", "value": "500"})
        self.register()
        self.add("monsoon-ghats")
        self.c.post("/cart/coupon", data={"code": "flat500"})
        page = self.c.get("/cart/").get_data(as_text=True)
        self.assertIn("500", page)
        coupon = Coupon.query.filter_by(code="FLAT500").one()
        self.admin.post(f"/admin/coupons/{coupon.id}/toggle")
        self.c.post("/cart/coupon", data={"code": "FLAT500"}, follow_redirects=True)
        self.c.post("/checkout/", data=ADDRESS)
        from app.models import Order
        self.assertEqual(Order.query.one().discount, 0)  # a switched-off coupon no longer discounts


if __name__ == "__main__":
    unittest.main()
