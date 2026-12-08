"""Every control on the public pages has a working backend behind it."""
import io
import os
import re
import unittest

from sqlalchemy.exc import OperationalError

from app.extensions import db
from app.models import ContactInquiry, Order, Painting, PaintingImage, User
from app.services import catalog
from tests.test_phase_d import PNG, Base

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


class AdminBase(Base):
    def admin(self):
        user = User(name="Ram", email="ram@example.com", role="admin")
        user.set_password("adminpass123")
        db.session.add(user)
        db.session.commit()
        client = self.app.test_client()
        client.post("/login", data={"email": "ram@example.com", "password": "adminpass123"})
        return client

    def save(self, client, painting, **files):
        data = {"title": painting.title, "price": str(painting.price), "medium": painting.medium,
                "category_id": "0", "listing_type": painting.listing_type,
                "stock_quantity": str(painting.stock_quantity), "is_published": "y"}
        data.update(files)
        return client.post(f"/admin/paintings/{painting.id}", data=data, content_type="multipart/form-data")

    def stored(self, path):
        return os.path.exists(os.path.join(self.app.config["UPLOAD_FOLDER"], path))


class ProductMediaTests(AdminBase):
    def test_gallery_and_video_reach_the_product_page(self):
        admin, p = self.admin(), self.painting("shiva-blue-hour")
        r = self.save(admin, p, gallery=[(io.BytesIO(PNG), "a.png"), (io.BytesIO(PNG), "b.png")],
                      video=(io.BytesIO(MP4), "story.mp4"))
        self.assertEqual(r.status_code, 302)
        media = PaintingImage.query.filter_by(painting_id=p.id).all()
        self.assertEqual(sorted(m.is_video for m in media), [False, False, True])
        html = self.c.get("/shop/shiva-blue-hour").get_data(as_text=True)
        for m in media:
            self.assertIn(f"/uploads/{m.path}", html)
        self.assertNotIn("label=In+room", html)  # real photos replace the placeholder thumbnails
        video = next(m for m in media if m.is_video)
        part = self.c.get(f"/uploads/{video.path}", headers={"Range": "bytes=0-9"})
        self.assertEqual(part.status_code, 206)  # browsers need ranges to seek
        part.close()

    def test_remove_and_replace_media_deletes_files(self):
        admin, p = self.admin(), self.painting("shiva-blue-hour")
        self.save(admin, p, gallery=[(io.BytesIO(PNG), "a.png")], video=(io.BytesIO(MP4), "one.mp4"))
        old = {m.is_video: (m.id, m.path) for m in PaintingImage.query.all()}
        self.save(admin, p, remove_media=str(old[False][0]), video=(io.BytesIO(MP4), "two.mp4"))
        left = PaintingImage.query.all()
        self.assertEqual([m.is_video for m in left], [True])
        self.assertNotEqual(left[0].path, old[True][1])
        self.assertFalse(self.stored(old[False][1]))
        self.assertFalse(self.stored(old[True][1]))
        new_path = left[0].path
        admin.post(f"/admin/paintings/{p.id}/delete")
        self.assertEqual(PaintingImage.query.count(), 0)
        self.assertFalse(self.stored(new_path))

    def test_bad_uploads_save_nothing(self):
        admin, p = self.admin(), self.painting("shiva-blue-hour")
        folder = os.path.join(self.app.config["UPLOAD_FOLDER"], "paintings")
        os.makedirs(folder, exist_ok=True)
        before = set(os.listdir(folder))
        r = self.save(admin, p, gallery=[(io.BytesIO(PNG), "ok.png")], video=(io.BytesIO(b"not a video"), "x.mp4"))
        self.assertIn(b"look like a real MP4", r.data)
        r = self.save(admin, p, gallery=[(io.BytesIO(PNG), f"{i}.png") for i in range(7)])
        self.assertIn(b"up to 6 gallery images", r.data)
        self.assertEqual(PaintingImage.query.count(), 0)
        self.assertEqual(set(os.listdir(folder)), before)

    def test_video_controls_exist_without_a_video(self):
        html = self.c.get("/shop/shiva-blue-hour").get_data(as_text=True)
        self.assertEqual(html.count('data-video=""'), 2)  # thumbnail and story tile


class HomeHeroTests(AdminBase):
    def test_hero_shows_newest_featured_photo(self):
        self.assertIn("Temple at Dusk, placeholder artwork", self.c.get("/").get_data(as_text=True))
        p = self.painting("golden-orbit")
        self.save(self.admin(), p, is_featured="y", image=(io.BytesIO(PNG), "g.png"))
        db.session.expire_all()
        html = self.c.get("/").get_data(as_text=True)
        self.assertIn(f'src="/uploads/{p.image}" alt="Golden Orbit"', html)
        self.assertNotIn("Temple at Dusk, placeholder artwork", html)


class PrivacyPolicyTests(Base):
    def test_policy_states_the_agreed_retention_and_is_honest_about_deletion(self):
        html = self.c.get("/privacy").get_data(as_text=True)
        for text in ["Order and invoice records:</strong> 8 years", "Payment transaction records:</strong> 8 years",
                     "contact form messages:</strong> 1 year", "until the account is deleted",
                     "Server and security logs:</strong> up to 1 year", "until you unsubscribe or withdraw",
                     "Nothing is deleted automatically", "Anonymising means", "How we store it securely",
                     "/newsletter/unsubscribe"]:
            self.assertIn(text, html)
        self.assertNotIn("automatically deleted", html.replace("Nothing is deleted automatically", ""))
        self.assertIn('href="/privacy"', self.c.get("/").get_data(as_text=True))  # linked from the footer


class FormTests(Base):
    def test_pickup_needs_no_address(self):
        self.register()
        self.add("monsoon-ghats")
        r = self.checkout(delivery_method="pickup", address="", pin_code="")
        self.assertIn("/checkout/pay/", r.headers.get("Location", ""))
        self.assertEqual(Order.query.one().shipping_address, "")

    def test_courier_still_needs_address(self):
        self.register()
        self.add("monsoon-ghats")
        r = self.checkout(address="", pin_code="")
        self.assertIn(b"Please enter your full address.", r.data)
        self.assertIn(b"Please enter your PIN code.", r.data)
        self.assertEqual(Order.query.count(), 0)

    def test_contact_errors_keep_what_was_typed(self):
        r = self.c.post("/contact", data={"name": "Meera", "email": "nope@", "message": "Do you paint murals?"})
        self.assertEqual(r.status_code, 400)
        html = r.get_data(as_text=True)
        self.assertIn('value="Meera"', html)
        self.assertIn(">Do you paint murals?</textarea>", html)
        self.assertIn("Please enter a valid email address.", html)
        self.assertEqual(ContactInquiry.query.count(), 0)

    def test_quote_request_is_labelled(self):
        self.assertIn('name="subject" value="Concept art quote"',
                      self.c.get("/about?topic=concept").get_data(as_text=True))
        self.assertNotIn('name="subject"', self.c.get("/about?topic=junk").get_data(as_text=True))
        self.c.post("/contact", data={"name": "S", "email": "s@example.com", "message": "A game project",
                                      "subject": "Concept art quote"})
        self.assertEqual(ContactInquiry.query.one().subject, "Concept art quote")

    def test_contact_links_follow_settings(self):
        html = self.c.get("/about").get_data(as_text=True)
        self.assertIn("[+91 number]", html)
        self.assertNotIn("wa.me", html)
        self.app.config.update(CONTACT_WHATSAPP="+91 90000 00000", CONTACT_EMAIL="hello@example.com")
        html = self.c.get("/about").get_data(as_text=True)
        self.assertIn("https://wa.me/919000000000", html)
        self.assertIn("mailto:hello@example.com", html)
        self.assertIn("https://wa.me/919000000000", self.c.get("/services").get_data(as_text=True))

    def test_price_slider_never_hides_the_ends(self):
        p = self.painting("golden-orbit")
        p.price = 61234
        db.session.commit()
        lo, hi = catalog.slider_bounds()
        self.assertEqual((hi - lo) % 500, 0)
        self.assertGreaterEqual(hi, 61234)
        html = self.c.get("/shop/").get_data(as_text=True)
        self.assertIn(f'name="price_max" min="{lo}" max="{hi}"', re.sub(r"\s+", " ", html))


class ErrorHandlingTests(Base):
    FETCH = {"X-Requested-With": "fetch", "Accept": "application/json"}

    def test_scripts_get_json_errors(self):
        r = self.c.post("/shop/wishlist/99999/toggle", headers=self.FETCH)
        self.assertEqual(r.status_code, 404)
        self.assertIn("error", r.get_json())
        self.assertIn(b"find that page", self.c.get("/nope").data)

    def test_database_failure_shows_a_page(self):
        self.app.config["PROPAGATE_EXCEPTIONS"] = False

        def boom():
            raise OperationalError("select", {}, Exception("db down"))

        self.app.view_functions["main.about"] = boom
        r = self.c.get("/about")
        self.assertEqual(r.status_code, 500)
        self.assertIn(b"Something went wrong", r.data)
        self.assertNotIn(b"db down", r.data)

    def test_wishlist_redirect_stays_on_site(self):
        pid = Painting.query.first().id
        r = self.c.post(f"/shop/wishlist/{pid}/toggle", headers={"Referer": "https://evil.example/x"})
        self.assertEqual(r.headers["Location"], "/shop/wishlist")


if __name__ == "__main__":
    unittest.main()
