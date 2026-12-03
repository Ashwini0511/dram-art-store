import io
import os
from decimal import Decimal

from app.extensions import db
from app.models import (Category, CommissionMessage, CommissionRequest, ContactInquiry, Order, Painting,
                        SketchVersion, User)
from tests.test_phase_d import ADDRESS, PNG, Base

BRIEF = {"service": "physical-painting", "idea": "Our family at the Pune ghats at dusk", "size": "20x30",
         "people": "2-3", "whatsapp": "+919876543210"}


class E(Base):
    """Shared helpers: a customer, an admin, and a paid custom painting."""

    def make_admin(self):
        admin = User(name="Ram", email="ram@example.com", role="admin")
        admin.set_password("adminpass123")
        db.session.add(admin)
        db.session.commit()
        client = self.app.test_client()
        r = client.post("/login", data={"email": "ram@example.com", "password": "adminpass123"})
        self.assertIn("/admin", r.headers["Location"])
        return client

    def pay_mock(self, client):
        order = Order.query.filter_by(payment_status="pending").one()
        client.post(f"/checkout/mock/{order.order_number}/success")
        return db.session.get(Order, order.id)

    def buy_custom(self, client=None):
        client = client or self.c
        client.post("/custom/", data=BRIEF)
        client.post("/checkout/", data=ADDRESS)
        self.pay_mock(client)
        return CommissionRequest.query.order_by(CommissionRequest.id.desc()).first()

    def upload_sketch(self, admin, c, note="Gold sky as you asked"):
        return admin.post(f"/admin/commissions/{c.id}/sketch", follow_redirects=True,
                          data={"sketch": (io.BytesIO(PNG), "s.png"), "note": note}, content_type="multipart/form-data")


class CommissionLifecycleTests(E):
    def setUp(self):
        super().setUp()
        self.register()
        self.c_ = self.buy_custom()
        self.admin = self.make_admin()
        self.url = f"/account/orders/c/{self.c_.id}"

    def stage(self):
        return db.session.get(CommissionRequest, self.c_.id).stage

    def test_orders_index_lands_on_custom_painting(self):
        r = self.c.get("/account/orders")
        self.assertIn(self.url, r.headers["Location"])
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("Ram is reading your brief", page)
        self.assertIn("waiting on Ram", page)
        self.assertNotIn("Approve sketch", page)

    def test_token_order_not_listed_twice(self):
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertEqual(page.count("Custom painting</strong>"), 1)

    def test_confirm_brief_rules(self):
        r = self.admin.post(f"/admin/commissions/{self.c_.id}/confirm", data={"price": "100"}, follow_redirects=True)
        self.assertIn(b"lower than the token", r.data)
        self.assertEqual(self.stage(), "received")
        self.admin.post(f"/admin/commissions/{self.c_.id}/confirm", data={"price": "70000"})
        self.assertEqual(self.stage(), "brief_confirmed")
        self.assertEqual(db.session.get(CommissionRequest, self.c_.id).final_price, Decimal("70000.00"))
        self.assertIn("Your brief is confirmed", self.c.get(self.url).get_data(as_text=True))

    def full_path_to_sketch(self):
        self.admin.post(f"/admin/commissions/{self.c_.id}/confirm", data={"price": "70000"})
        self.upload_sketch(self.admin, self.c_)

    def test_sketch_review_flow_with_revision_limit(self):
        # cannot sketch before the brief is confirmed
        r = self.upload_sketch(self.admin, self.c_)
        self.assertIn(b"after the brief is confirmed", r.data)
        self.assertEqual(SketchVersion.query.count(), 0)

        self.full_path_to_sketch()
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("Your sketch is ready", page)
        self.assertIn("your turn", page)
        self.assertIn("Approve sketch", page)
        self.assertIn("2 sketch revisions left", page)
        sketch = SketchVersion.query.one()
        self.assertEqual(self.c.get(f"/custom/file/sketch/{sketch.id}").status_code, 200)

        # admin cannot stack a second sketch while the customer hasn't answered
        r = self.upload_sketch(self.admin, self.c_)
        self.assertIn(b"hasn&#39;t responded", r.data)

        self.c.post(f"{self.url}/change", data={"note": "Make the temple larger"})
        self.assertEqual(SketchVersion.query.one().status, "changes_requested")
        self.assertIn(b"Make the temple larger", self.c.get(self.url).data)
        self.assertIn("Ram is revising your sketch", self.c.get(self.url).get_data(as_text=True))

        self.upload_sketch(self.admin, self.c_, "Bigger temple")  # v2
        self.c.post(f"{self.url}/change", data={"note": "A bit warmer"})
        self.upload_sketch(self.admin, self.c_, "Warmer")  # v3
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("0 sketch revisions left", page)
        self.assertNotIn("Request a change", page)
        r = self.c.post(f"{self.url}/change", data={"note": "One more"}, follow_redirects=True)
        self.assertIn(b"used all included", r.data)

        self.c.post(f"{self.url}/approve")
        self.assertEqual(self.stage(), "painting")
        r = self.c.post(f"{self.url}/approve", follow_redirects=True)
        self.assertIn(b"no sketch waiting", r.data)

    def test_balance_payment_and_shipping(self):
        self.full_path_to_sketch()
        # balance can't be paid yet
        self.assertEqual(self.c.get(f"{self.url}/pay-balance").status_code, 302)
        self.c.post(f"{self.url}/approve")
        self.assertEqual(self.admin.post(f"/admin/commissions/{self.c_.id}/final").status_code, 302)
        self.assertEqual(self.stage(), "final")

        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("Your painting is ready", page)
        self.assertIn("57,000", page)  # 70000 confirmed - 13000 token
        form = self.c.get(f"{self.url}/pay-balance")
        self.assertEqual(form.status_code, 200)

        r = self.c.post(f"{self.url}/pay-balance", data={**ADDRESS, "payment_method": "UPI"})
        order = Order.query.filter_by(payment_status="pending").one()
        self.assertIn(order.order_number, r.headers["Location"])
        self.assertEqual((order.total_amount, order.items[0].kind), (Decimal("57000.00"), "balance"))
        self.pay_mock(self.c)
        c = db.session.get(CommissionRequest, self.c_.id)
        self.assertTrue(c.balance_paid)
        self.assertEqual(c.balance_order_id, order.id)
        self.assertEqual(self.c.get(f"{self.url}/pay-balance").status_code, 302)  # nothing more to pay
        self.assertIn("Ram is packing your painting", self.c.get(self.url).get_data(as_text=True))

        # admin ships it; the customer sees tracking
        self.admin.post(f"/admin/orders/{order.id}", data={"order_status": "shipped", "tracking_ref": "BD12345",
                                                           "expected_delivery": "2027-01-15"})
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("Your painting has shipped", page)
        self.assertIn("BD12345", page)

    def test_final_with_balance_covered_by_token(self):
        self.admin.post(f"/admin/commissions/{self.c_.id}/confirm", data={"price": "13000"})  # == token
        self.upload_sketch(self.admin, self.c_)
        self.c.post(f"{self.url}/approve")
        self.admin.post(f"/admin/commissions/{self.c_.id}/final")
        c = db.session.get(CommissionRequest, self.c_.id)
        self.assertTrue(c.balance_paid)

    def test_messages(self):
        self.c.post(f"{self.url}/message", data={"body": "Hello Ram!"})
        self.c.post(f"{self.url}/message", data={"body": "   "})
        self.c.post(f"{self.url}/message", data={"body": "x" * 1001})
        self.assertEqual(CommissionMessage.query.count(), 1)
        self.admin.post(f"/admin/commissions/{self.c_.id}/message", data={"body": "Namaste!"})
        page = self.c.get(self.url).get_data(as_text=True)
        self.assertIn("bubble--customer\">Hello Ram!", page)
        self.assertIn("bubble--artist\">Namaste!", page)

    def test_messages_are_escaped(self):
        self.c.post(f"{self.url}/message", data={"body": "<script>alert(1)</script>"})
        self.assertNotIn("<script>alert(1)</script>", self.c.get(self.url).get_data(as_text=True))

    def test_other_customer_cannot_see_or_act(self):
        self.full_path_to_sketch()
        other = self.app.test_client()
        self.register(client=other, email="other@example.com", name="Other")
        self.assertEqual(other.get(self.url).status_code, 404)
        for action in ("approve", "change", "message", "pay-balance"):
            self.assertEqual(other.post(f"{self.url}/{action}", data={"note": "x", "body": "x"}).status_code, 404, action)
        self.assertEqual(SketchVersion.query.one().status, "pending")

    def test_draft_commissions_are_not_orders(self):
        self.c.post("/custom/", data=BRIEF)  # a second one, still in the bag
        draft = CommissionRequest.query.filter_by(stage="draft").one()
        self.assertEqual(self.c.get(f"/account/orders/c/{draft.id}").status_code, 404)


class RegularOrderTests(E):
    def test_my_orders_for_a_painting(self):
        self.register()
        self.add("shiva-blue-hour")
        self.c.post("/checkout/", data=ADDRESS)
        pending = Order.query.one()
        self.assertEqual(self.c.get(f"/account/orders/o/{pending.order_number}").status_code, 404)  # unpaid
        self.pay_mock(self.c)
        r = self.c.get("/account/orders")
        self.assertIn(pending.order_number, r.headers["Location"])
        page = self.c.get(f"/account/orders/o/{pending.order_number}").get_data(as_text=True)
        self.assertIn("Order placed", page)
        self.assertIn("Shiva, Blue Hour", page)
        other = self.app.test_client()
        self.register(client=other, email="other@example.com", name="Other")
        self.assertEqual(other.get(f"/account/orders/o/{pending.order_number}").status_code, 404)
        self.assertIn("No orders", other.get("/account/orders").get_data(as_text=True))

    def test_account_requires_login(self):
        self.assertEqual(self.c.get("/account/orders").status_code, 302)


class AdminAccessTests(E):
    URLS = ["/admin/", "/admin/paintings", "/admin/paintings/new", "/admin/paintings/1", "/admin/categories",
            "/admin/inventory", "/admin/orders", "/admin/commissions", "/admin/inquiries"]

    def test_anonymous_redirected_to_login(self):
        for url in self.URLS:
            r = self.c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login", r.headers["Location"])

    def test_customer_forbidden_everywhere(self):
        self.register()
        for url in self.URLS:
            self.assertEqual(self.c.get(url).status_code, 403, url)
        for url in ["/admin/paintings/1/delete", "/admin/inventory/1", "/admin/categories", "/admin/inquiries/1/toggle"]:
            self.assertEqual(self.c.post(url, data={"stock": "5", "name": "x"}).status_code, 403, url)
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)

    def test_admin_can_open_every_page(self):
        admin = self.make_admin()
        for url in self.URLS:
            self.assertEqual(admin.get(url).status_code, 200, url)
        self.assertEqual(admin.get("/admin/paintings/9999").status_code, 404)

    def test_every_admin_route_is_guarded(self):
        """Catch any future admin route that forgets protection: all must reject anonymous users."""
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.startswith("admin."):
                url = rule.rule
                for arg in rule.arguments:
                    url = url.replace(f"<int:{arg}>", "1")
                method = "POST" if "POST" in rule.methods else "GET"
                r = self.c.open(url, method=method)
                self.assertIn(r.status_code, (302, 401), f"{rule.endpoint} is not protected")


class AdminPaintingTests(E):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()

    def form(self, **over):
        data = {"title": "Lotus Pond", "price": "15000", "category_id": "0", "medium": "Acrylic",
                "listing_type": "original", "stock_quantity": "1", "is_published": "y", "size_bucket": "",
                "colour_mood": "", "subject": "", "badge": ""}
        data.update(over)
        return data

    def test_create_with_image_edit_and_delete(self):
        r = self.admin.post("/admin/paintings/new", content_type="multipart/form-data", follow_redirects=True,
                            data={**self.form(), "image": (io.BytesIO(PNG), "lotus.png")})
        self.assertIn(b"Painting added", r.data)
        p = Painting.query.filter_by(slug="lotus-pond").one()
        self.assertRegex(p.image, r"^paintings/[0-9a-f]{32}\.png$")
        self.assertTrue(os.path.exists(os.path.join(self.app.config["UPLOAD_FOLDER"], p.image)))
        self.assertEqual(self.c.get("/shop/lotus-pond").status_code, 200)  # live in the shop
        self.assertEqual(self.c.get(f"/uploads/{p.image}").status_code, 200)

        old = p.image
        self.admin.post(f"/admin/paintings/{p.id}", content_type="multipart/form-data",
                        data={**self.form(title="Lotus Pond II", price="16000", slug="lotus-pond"),
                              "image": (io.BytesIO(PNG), "new.png")})
        p = db.session.get(Painting, p.id)
        self.assertEqual((p.title, p.price), ("Lotus Pond II", Decimal("16000.00")))
        self.assertNotEqual(p.image, old)
        self.assertFalse(os.path.exists(os.path.join(self.app.config["UPLOAD_FOLDER"], old)))  # old file cleaned up

        self.admin.post(f"/admin/paintings/{p.id}/delete")
        self.assertIsNone(db.session.get(Painting, p.id))
        self.assertFalse(os.path.exists(os.path.join(self.app.config["UPLOAD_FOLDER"], p.image)))

    def test_validation_and_bad_uploads(self):
        r = self.admin.post("/admin/paintings/new", data=self.form(title="", price="-5"))
        self.assertEqual(Painting.query.filter_by(medium="Acrylic").count(), 2)  # only the seeded ones
        self.assertIn(b"field__error", r.data)
        for name, body in [("shell.php", b"<?php ?>"), ("fake.png", b"not a png at all")]:
            self.admin.post("/admin/paintings/new", content_type="multipart/form-data",
                            data={**self.form(title="Bad"), "image": (io.BytesIO(body), name)})
        self.assertIsNone(Painting.query.filter_by(title="Bad").first())

    def test_slug_collision_gets_suffix(self):
        for _ in range(2):
            self.admin.post("/admin/paintings/new", data=self.form(title="Same Name"))
        slugs = sorted(p.slug for p in Painting.query.filter(Painting.title == "Same Name"))
        self.assertEqual(slugs, ["same-name", "same-name-2"])

    def test_cannot_delete_ordered_painting_but_can_hide_it(self):
        self.register()
        self.add("shiva-blue-hour")
        self.c.post("/checkout/", data=ADDRESS)
        p = self.painting("shiva-blue-hour")
        r = self.admin.post(f"/admin/paintings/{p.id}/delete", follow_redirects=True)
        self.assertIn(b"appears in orders", r.data)
        self.assertIsNotNone(db.session.get(Painting, p.id))
        self.admin.post(f"/admin/inventory/{p.id}", data={"stock": "0"})  # unchecked 'published' hides it
        self.assertEqual(self.app.test_client().get("/shop/shiva-blue-hour").status_code, 404)

    def test_inventory_updates_drive_availability(self):
        p = self.painting("temple-study")  # sold
        self.assertIn(b"Sold", self.c.get("/shop/temple-study").data)
        self.admin.post(f"/admin/inventory/{p.id}", data={"stock": "1", "published": "y"})
        page = self.c.get("/shop/temple-study").get_data(as_text=True)
        self.assertIn("In stock", page)
        r = self.admin.post(f"/admin/inventory/{p.id}", data={"stock": "-3", "published": "y"}, follow_redirects=True)
        self.assertIn(b"whole number", r.data)
        self.assertEqual(db.session.get(Painting, p.id).stock_quantity, 1)
        self.admin.post(f"/admin/inventory/{p.id}", data={"stock": "abc", "published": "y"})
        self.assertEqual(db.session.get(Painting, p.id).stock_quantity, 1)

    def test_categories(self):
        self.admin.post("/admin/categories", data={"name": "Sculpture"})
        cat = Category.query.filter_by(name="Sculpture").one()
        self.assertEqual(cat.slug, "sculpture")
        r = self.admin.post("/admin/categories", data={"name": "sculpture"}, follow_redirects=True)
        self.assertIn(b"already exists", r.data)
        self.admin.post(f"/admin/categories/{cat.id}/edit", data={"name": "Sculptures", "description": "3D"})
        self.assertEqual(db.session.get(Category, cat.id).name, "Sculptures")
        used = Category.query.filter_by(name="Originals").one()
        r = self.admin.post(f"/admin/categories/{used.id}/delete", follow_redirects=True)
        self.assertIn(b"Move or delete", r.data)
        self.assertIsNotNone(db.session.get(Category, used.id))
        self.admin.post(f"/admin/categories/{cat.id}/delete")
        self.assertIsNone(db.session.get(Category, cat.id))


class AdminOrderTests(E):
    def setUp(self):
        super().setUp()
        self.admin = self.make_admin()
        self.register()
        self.add("shiva-blue-hour")
        self.c.post("/checkout/", data=ADDRESS)
        self.order = self.pay_mock(self.c)

    def test_update_status_and_tracking_visible_to_customer(self):
        r = self.admin.post(f"/admin/orders/{self.order.id}", follow_redirects=True,
                            data={"order_status": "shipped", "tracking_ref": "AWB777", "expected_delivery": "2027-02-01"})
        self.assertIn(b"Order updated", r.data)
        page = self.c.get(f"/account/orders/o/{self.order.order_number}").get_data(as_text=True)
        self.assertIn("Shipped", page)
        self.assertIn("AWB777", page)
        self.assertIn("arrives 01 Feb", self.c.get("/account/orders/o/" + self.order.order_number).get_data(as_text=True))

    def test_cancel_returns_stock_and_cannot_reopen(self):
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 0)
        self.admin.post(f"/admin/orders/{self.order.id}", data={"order_status": "cancelled"})
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)
        self.admin.post(f"/admin/orders/{self.order.id}", data={"order_status": "cancelled"})  # idempotent
        self.assertEqual(self.painting("shiva-blue-hour").stock_quantity, 1)
        r = self.admin.post(f"/admin/orders/{self.order.id}", data={"order_status": "processing"}, follow_redirects=True)
        self.assertIn(b"can&#39;t be reopened", r.data)
        self.assertEqual(db.session.get(Order, self.order.id).order_status, "cancelled")

    def test_invalid_status_rejected_and_unpaid_not_updatable(self):
        self.admin.post(f"/admin/orders/{self.order.id}", data={"order_status": "teleported"})
        self.assertEqual(db.session.get(Order, self.order.id).order_status, "placed")
        self.add("monsoon-ghats")
        self.c.post("/checkout/", data=ADDRESS)
        pending = Order.query.filter_by(payment_status="pending").one()
        r = self.admin.post(f"/admin/orders/{pending.id}", data={"order_status": "shipped"}, follow_redirects=True)
        self.assertIn(b"Only paid orders", r.data)
        self.assertEqual(db.session.get(Order, pending.id).order_status, "placed")

    def test_orders_list_filters(self):
        self.assertIn(self.order.order_number.encode(), self.admin.get("/admin/orders").data)
        self.assertNotIn(self.order.order_number.encode(), self.admin.get("/admin/orders?status=pending").data)
        self.assertIn(self.order.order_number.encode(), self.admin.get("/admin/orders?status=all").data)

    def test_dashboard_numbers(self):
        page = self.admin.get("/admin/").get_data(as_text=True)
        self.assertIn("48,000", page)  # revenue
        self.assertIn(self.order.order_number, page)
        self.admin.post(f"/admin/orders/{self.order.id}", data={"order_status": "cancelled"})
        self.assertNotIn("₹48,000", self.admin.get("/admin/").get_data(as_text=True).split("Revenue")[1].split("excluding")[0])


class AdminInquiryTests(E):
    def test_inquiries_inbox(self):
        self.c.post("/contact", data={"name": "Meera", "email": "meera@example.com", "message": "Do you do murals?"})
        admin = self.make_admin()
        self.assertIn(b"Do you do murals?", admin.get("/admin/inquiries").data)
        self.assertIn("1</b>", admin.get("/admin/").get_data(as_text=True))  # nav badge
        row = ContactInquiry.query.one()
        admin.post(f"/admin/inquiries/{row.id}/toggle")
        self.assertTrue(db.session.get(ContactInquiry, row.id).handled)
        self.assertNotIn("1</b>", admin.get("/admin/").get_data(as_text=True))
