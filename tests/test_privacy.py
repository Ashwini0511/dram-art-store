"""Privacy tools: erase / anonymise a person, unsubscribe, and clearing out old records."""
import io
import os
import re
import unittest
from datetime import timedelta

from app.extensions import db
from app.models import (CartItem, CommissionMessage, CommissionRequest, ContactInquiry, NewsletterSubscriber, Order,
                        User, WishlistItem, now)
from app.services import orders, privacy
from tests.test_phase_d import PNG, Base
from tests.test_wiring import AdminBase

BRIEF = {"service": "physical-painting", "idea": "Family at the ghats", "size": "20x30", "people": "2-3",
         "whatsapp": "+919876543210"}


class ErasePersonTests(AdminBase):
    def buyer(self, paid=False, custom=False, photo=False, delivered=True):
        self.register()
        self.c.post("/shop/wishlist/1/toggle")
        self.add("golden-orbit" if paid else "neon-dusk")
        if custom:
            data = {**BRIEF}
            if photo:
                data["photos"] = (io.BytesIO(PNG), "p.png")
            self.c.post("/custom/", data=data, content_type="multipart/form-data")
        self.checkout()
        order = Order.query.first()
        if paid:
            orders.finalize_payment(order.id, "pay_1")
            if delivered:
                order.order_status = "delivered"
                db.session.commit()
        self.c.post("/contact", data={"name": "B", "email": "buyer@example.com", "message": "Hello Ram"})
        self.c.post("/newsletter", data={"email": "buyer@example.com"})
        return User.query.filter_by(email="buyer@example.com").one()

    def test_person_with_no_records_is_deleted_completely(self):
        user = self.buyer(paid=False)
        done = privacy.erase_person("Buyer@Example.com")
        self.assertIn("deleted the account completely", done)
        self.assertEqual((User.query.filter_by(email="buyer@example.com").count(), Order.query.count(),
                          CartItem.query.count(), WishlistItem.query.count(), ContactInquiry.query.count(),
                          NewsletterSubscriber.query.count()), (0, 0, 0, 0, 0, 0))
        self.assertIsNone(db.session.get(User, user.id))

    def test_person_with_orders_is_anonymised_and_orders_stay(self):
        user = self.buyer(paid=True)
        privacy.erase_person("buyer@example.com")
        db.session.expire_all()
        user = db.session.get(User, user.id)
        self.assertEqual((user.name, user.phone), ("Deleted customer", None))
        self.assertTrue(user.email.endswith("@anonymised.invalid"))
        order = Order.query.one()
        self.assertEqual((order.payment_status, order.total_amount > 0, order.contact_email), ("paid", True, "buyer@example.com"))
        self.assertEqual((ContactInquiry.query.count(), NewsletterSubscriber.query.count()), (0, 0))
        self.assertEqual(self.app.test_client().post("/login", data={
            "email": user.email, "password": "supersecret1"}).status_code, 200)  # still rejected
        self.assertFalse(user.check_password("supersecret1"))

    def test_include_orders_also_clears_contact_details(self):
        self.buyer(paid=True)
        privacy.erase_person("buyer@example.com", include_orders=True)
        order = Order.query.one()
        self.assertEqual((order.contact_email, order.contact_phone, order.shipping_address, order.pin_code),
                         (None, None, None, None))
        self.assertEqual(order.items[0].title, "Golden Orbit")

    def test_custom_painting_details_and_photos_are_removed(self):
        self.buyer(paid=True, custom=True, photo=True)
        c = CommissionRequest.query.one()
        c.stage = "final"
        c.balance_paid = True
        order = Order.query.first()
        order.order_status = "delivered"
        db.session.add(CommissionMessage(commission_id=c.id, sender="customer", body="my private note"))
        db.session.commit()
        path = os.path.join(self.app.config["PRIVATE_UPLOAD_FOLDER"], c.images[0].path)
        self.assertTrue(os.path.exists(path))
        privacy.erase_person("buyer@example.com")
        db.session.expire_all()
        c = CommissionRequest.query.one()
        self.assertEqual((c.idea, c.whatsapp, len(c.images), c.stage), ("[removed]", None, 0, "final"))
        self.assertEqual([m.body for m in c.messages], ["[removed]"])
        self.assertFalse(os.path.exists(path))

    def test_work_in_progress_blocks_unless_forced(self):
        self.buyer(paid=True, delivered=False)  # paid but not yet shipped
        with self.assertRaises(privacy.PrivacyError) as ctx:
            privacy.erase_person("buyer@example.com")
        self.assertIn("still placed", str(ctx.exception))
        self.assertEqual(User.query.filter_by(email="buyer@example.com").count(), 1)
        privacy.erase_person("buyer@example.com", force=True)
        self.assertEqual(User.query.filter_by(email="buyer@example.com").count(), 0)

    def test_administrators_are_never_erased(self):
        self.admin()
        with self.assertRaises(privacy.PrivacyError):
            privacy.erase_person("ram@example.com")
        self.assertEqual(User.query.filter_by(email="ram@example.com").count(), 1)

    def test_unpaid_stock_is_returned(self):
        self.register()
        self.add("golden-orbit")
        self.checkout()  # holds the only original
        db.session.expire_all()
        self.assertEqual(self.painting("golden-orbit").stock_quantity, 0)
        privacy.erase_person("buyer@example.com")
        db.session.expire_all()
        self.assertEqual(self.painting("golden-orbit").stock_quantity, 1)

    def test_enquiry_or_subscriber_without_an_account(self):
        self.c.post("/contact", data={"name": "X", "email": "x@example.com", "message": "Hello Ram"})
        self.c.post("/newsletter", data={"email": "X@Example.com"})
        done = privacy.erase_person("x@example.com")
        self.assertIn("no account with that email", done)
        self.assertEqual((ContactInquiry.query.count(), NewsletterSubscriber.query.count()), (0, 0))


class AdminPageTests(AdminBase):
    def test_only_admins_can_use_the_page(self):
        self.register()
        for method, url in [("get", "/admin/privacy"), ("post", "/admin/privacy/erase"), ("post", "/admin/privacy/clean"),
                            ("get", "/admin/privacy/subscribers.csv")]:
            self.assertEqual(getattr(self.c, method)(url).status_code, 403, url)
        self.assertEqual(getattr(self.app.test_client(), "get")("/admin/privacy").status_code, 302)

    def test_lookup_and_erase_from_the_page(self):
        self.register()
        self.c.post("/contact", data={"name": "B", "email": "buyer@example.com", "message": "Hello Ram"})
        admin = self.admin()
        html = admin.get("/admin/privacy?email=buyer@example.com").get_data(as_text=True)
        self.assertIn("will be deleted completely", html)
        r = admin.post("/admin/privacy/erase", data={"email": "buyer@example.com"}, follow_redirects=True)
        self.assertIn(b"deleted the account completely", r.data)
        self.assertEqual((User.query.filter_by(email="buyer@example.com").count(), ContactInquiry.query.count()), (0, 0))

    def test_clean_buttons(self):
        db.session.add(ContactInquiry(name="Old", email="o@example.com", message="x",
                                      created_at=now() - timedelta(days=400)))
        db.session.add(ContactInquiry(name="New", email="n@example.com", message="y"))
        db.session.commit()
        admin = self.admin()
        self.assertIn("older than 365 days: <strong>1</strong>", admin.get("/admin/privacy").get_data(as_text=True))
        admin.post("/admin/privacy/clean", data={"what": "enquiries"})
        self.assertEqual([i.name for i in ContactInquiry.query.all()], ["New"])
        self.assertEqual(admin.post("/admin/privacy/clean", data={"what": "x"}).status_code, 400)


class NewsletterTests(AdminBase):
    def subscribe(self, email="fan@example.com"):
        self.c.post("/newsletter", data={"email": email})

    def test_personal_link_asks_first_then_unsubscribes(self):
        self.subscribe()
        link = privacy.unsubscribe_token("fan@example.com")
        page = self.c.get(f"/newsletter/unsubscribe/{link}")
        self.assertIn(b"fan@example.com", page.data)
        self.assertEqual(NewsletterSubscriber.query.count(), 1)  # opening the link changes nothing
        r = self.c.post(f"/newsletter/unsubscribe/{link}")
        self.assertIn(b"has been removed", r.data)
        self.assertEqual(NewsletterSubscriber.query.count(), 0)

    def test_forged_link_is_refused(self):
        self.subscribe()
        r = self.c.post("/newsletter/unsubscribe/not-a-real-token")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(NewsletterSubscriber.query.count(), 1)

    def test_form_removes_without_revealing_who_is_subscribed(self):
        self.subscribe()
        a = self.c.post("/newsletter/unsubscribe", data={"email": "fan@example.com"}).get_data(as_text=True)
        b = self.c.post("/newsletter/unsubscribe", data={"email": "nobody@example.com"}).get_data(as_text=True)
        self.assertEqual(NewsletterSubscriber.query.count(), 0)
        self.assertIn("If <strong>fan@example.com</strong> was subscribed", a)
        self.assertIn("If <strong>nobody@example.com</strong> was subscribed", b)
        self.assertEqual(self.c.post("/newsletter/unsubscribe", data={"email": "bad"}).status_code, 400)

    def test_csv_links_work_and_formulas_are_neutralised(self):
        self.subscribe("fan@example.com")
        db.session.add(NewsletterSubscriber(email="=cmd@example.com"))
        db.session.commit()
        text = self.admin().get("/admin/privacy/subscribers.csv").get_data(as_text=True)
        self.assertIn("'=cmd@example.com", text)
        link = re.search(r"http\S+/newsletter/unsubscribe/(\S+)", text).group(1).strip()
        self.assertEqual(privacy.email_from_token(link), "fan@example.com")

    def test_admin_can_remove_a_subscriber(self):
        self.subscribe()
        admin = self.admin()
        admin.post(f"/admin/privacy/subscribers/{NewsletterSubscriber.query.one().id}/remove")
        self.assertEqual(NewsletterSubscriber.query.count(), 0)


class CommandTests(Base):
    def run_cli(self, *args, **kw):
        return self.app.test_cli_runner().invoke(args=list(args), **kw)

    def test_cleanup_only_counts_until_applied(self):
        db.session.add(ContactInquiry(name="Old", email="o@example.com", message="x", created_at=now() - timedelta(days=400)))
        self.register()
        self.add("golden-orbit")
        self.checkout()
        order = Order.query.one()
        order.created_at = now() - timedelta(days=3000)
        db.session.commit()
        r = self.run_cli("cleanup-old-data")
        self.assertIn("Would delete 1 contact enquiries", r.output)
        self.assertIn("Would anonymise 1 orders", r.output)
        self.assertEqual((ContactInquiry.query.count(), Order.query.one().contact_email), (1, "buyer@example.com"))
        r = self.run_cli("cleanup-old-data", "--apply")
        self.assertIn("Deleted 1 contact enquiries", r.output)
        db.session.expire_all()
        order = Order.query.one()
        self.assertEqual((ContactInquiry.query.count(), order.contact_email, order.shipping_address, order.total_amount > 0),
                         (0, None, None, True))

    def test_erase_person_shows_first_and_acts_only_with_yes(self):
        self.register()
        r = self.run_cli("erase-person", "--email", "buyer@example.com")
        self.assertIn("Nothing changed", r.output)
        self.assertEqual(User.query.count(), 1)
        r = self.run_cli("erase-person", "--email", "buyer@example.com", "--yes")
        self.assertIn("deleted the account completely", r.output)
        self.assertEqual(User.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
