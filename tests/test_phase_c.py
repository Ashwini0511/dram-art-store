import unittest

from app import create_app
from app.extensions import db
from app.models import ContactInquiry, NewsletterSubscriber, Painting
from config import TestConfig


class PhaseCTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.app.test_cli_runner().invoke(args=["seed"])
        self.c = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def titles(self, url):
        html = self.c.get(url).get_data(as_text=True)
        return [p.title for p in Painting.query.all() if f">{p.title}</a></h3>" in html]

    # ---- shop
    def test_default_order_and_count(self):
        html = self.c.get("/shop/").get_data(as_text=True)
        self.assertIn("7 pieces", html)
        self.assertLess(html.index("Shiva, Blue Hour"), html.index("Temple Study"))

    def test_search(self):
        self.assertEqual(self.titles("/shop/?q=monsoon"), ["Monsoon Ghats"])
        self.assertEqual(self.titles("/shop/?q=zzzz"), [])
        self.assertIn("No paintings match", self.c.get("/shop/?q=zzzz").get_data(as_text=True))

    def test_filters(self):
        self.assertEqual(set(self.titles("/shop/?type=digital")), {"Neon Dusk", "Fort at First Light"})
        self.assertEqual(self.titles("/shop/?type=made_to_order"), ["Custom portrait"])
        self.assertEqual(set(self.titles("/shop/?medium=Watercolour&medium=Pencil")),
                         {"Monsoon Ghats", "Temple Study"})
        self.assertEqual(self.titles("/shop/?mood=teal"), ["Monsoon Ghats"])
        self.assertEqual(set(self.titles("/shop/?size=small&subject=Landscape")),
                         {"Monsoon Ghats", "Fort at First Light", "Temple Study"})
        self.assertEqual(set(self.titles("/shop/?price_min=40000")), {"Shiva, Blue Hour", "Golden Orbit"})

    def test_sort(self):
        asc = self.c.get("/shop/?sort=price_asc").get_data(as_text=True)
        desc = self.c.get("/shop/?sort=price_desc").get_data(as_text=True)
        self.assertLess(asc.index("Neon Dusk"), asc.index("Golden Orbit"))
        self.assertLess(desc.index("Golden Orbit"), desc.index("Neon Dusk"))

    def test_bad_params_do_not_crash(self):
        for url in ["/shop/?page=abc", "/shop/?price_min=abc", "/shop/?sort=drop", "/shop/?page=99",
                    "/shop/?size=huge", "/shop/?q=%27%3B--"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)

    def test_pagination(self):
        for i in range(12):
            db.session.add(Painting(title=f"Extra {i}", slug=f"extra-{i}", price=100, stock_quantity=1))
        db.session.commit()
        page1 = self.c.get("/shop/").get_data(as_text=True)
        page2 = self.c.get("/shop/?page=2").get_data(as_text=True)
        self.assertIn("19 pieces", page1)
        self.assertIn('rel="next"', page1)
        self.assertIn('rel="prev"', page2)

    # ---- wishlist
    def test_wishlist_guest_toggle(self):
        p = Painting.query.filter_by(slug="shiva-blue-hour").one()
        r = self.c.post(f"/shop/wishlist/{p.id}/toggle", headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json(), {"saved": True, "count": 1})
        self.assertIn("Shiva, Blue Hour", self.c.get("/shop/wishlist").get_data(as_text=True))
        r = self.c.post(f"/shop/wishlist/{p.id}/toggle", headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json(), {"saved": False, "count": 0})
        self.assertEqual(self.c.post("/shop/wishlist/9999/toggle").status_code, 404)

    # ---- newsletter / contact
    def test_newsletter(self):
        self.c.post("/newsletter", data={"email": "Fan@Example.com"})
        self.assertEqual(NewsletterSubscriber.query.one().email, "fan@example.com")
        self.c.post("/newsletter", data={"email": "fan@example.com"})  # duplicate
        self.c.post("/newsletter", data={"email": "not-an-email"})
        self.assertEqual(NewsletterSubscriber.query.count(), 1)

    def test_contact_email_phone_and_validation(self):
        self.c.post("/contact", data={"name": "A", "email": "a@b.com", "message": "Hello Ram"})
        self.c.post("/contact", data={"name": "B", "email": "+91 98765 43210", "message": "Hello Ram"})
        self.c.post("/contact", data={"name": "C", "email": "bad@", "message": "Hello Ram"})
        self.c.post("/contact", data={"name": "", "email": "a@b.com", "message": "Hello Ram"})
        rows = ContactInquiry.query.order_by(ContactInquiry.id).all()
        self.assertEqual([(r.name, r.email, r.phone) for r in rows],
                         [("A", "a@b.com", None), ("B", None, "+91 98765 43210")])

    def test_csrf_enforced_when_enabled(self):
        class Strict(TestConfig):
            WTF_CSRF_ENABLED = True
        app = create_app(Strict)
        with app.app_context():
            self.assertEqual(app.test_client().post("/newsletter", data={"email": "a@b.com"}).status_code, 400)

    # ---- portfolio / journal filters
    def test_portfolio_and_journal_filters(self):
        html = self.c.get("/portfolio?category=Sketch").get_data(as_text=True)
        self.assertIn("Temple Study", html)
        self.assertNotIn("Neon Dusk", html)
        # an unknown category is ignored rather than erroring
        self.assertIn("Neon Dusk", self.c.get("/portfolio?category=Nope").get_data(as_text=True))
        html = self.c.get("/journal/?category=Guides").get_data(as_text=True)
        self.assertIn("Choosing the right size", html)
        self.assertNotIn("Why I paint in indigo", html)


if __name__ == "__main__":
    unittest.main()
