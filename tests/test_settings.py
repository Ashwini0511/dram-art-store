from app.extensions import db
from app.models import User
from app.services import throttle
from tests.test_phase_e import E


class SettingsTests(E):
    def setUp(self):
        super().setUp()
        self.register()  # buyer@example.com / supersecret1
        throttle.clear_all()

    def user(self):
        return User.query.filter_by(id=1).one()

    def profile(self, **over):
        data = {"name": "Buyer One", "email": "buyer@example.com", "phone": "", "current_password": ""}
        data.update(over)
        return self.c.post("/account/settings/profile", data=data, follow_redirects=True)

    def test_requires_login_and_page_loads(self):
        self.assertEqual(self.app.test_client().get("/account/settings").status_code, 302)
        page = self.c.get("/account/settings").get_data(as_text=True)
        self.assertIn("Account", page)
        self.assertIn("buyer@example.com", page)

    def test_change_name_and_phone_without_password(self):
        r = self.profile(name="New Name", phone="+91 98765 43210")
        self.assertIn(b"details are saved", r.data)
        u = self.user()
        self.assertEqual((u.name, u.phone, u.email), ("New Name", "+91 98765 43210", "buyer@example.com"))

    def test_change_email_needs_correct_password(self):
        r = self.profile(email="new@example.com")
        self.assertIn(b"current password is incorrect", r.data)
        self.assertEqual(self.user().email, "buyer@example.com")
        r = self.profile(email="new@example.com", current_password="wrongwrong")
        self.assertEqual(self.user().email, "buyer@example.com")
        r = self.profile(email="  NEW@Example.com ", current_password="supersecret1")
        self.assertIn(b"details are saved", r.data)
        self.assertEqual(self.user().email, "new@example.com")  # trimmed and lower-cased
        # can log in with the new address, not the old one
        self.c.post("/logout")
        self.assertEqual(self.c.post("/login", data={"email": "new@example.com", "password": "supersecret1"}).status_code, 302)
        self.c.post("/logout")
        self.assertEqual(self.c.post("/login", data={"email": "buyer@example.com", "password": "supersecret1"}).status_code, 200)

    def test_email_cannot_collide_with_another_account(self):
        other = self.app.test_client()
        self.register(client=other, email="taken@example.com", name="Other")
        r = self.profile(email="taken@example.com", current_password="supersecret1")
        self.assertIn(b"already used", r.data)
        self.assertEqual(self.user().email, "buyer@example.com")

    def test_invalid_input_rejected(self):
        self.profile(email="not-an-email", current_password="supersecret1")
        self.profile(name="")
        self.profile(phone="abc")
        u = self.user()
        self.assertEqual((u.email, u.name), ("buyer@example.com", "Buyer One"))

    def test_change_password(self):
        r = self.c.post("/account/settings/password", follow_redirects=True,
                        data={"current_password": "supersecret1", "new_password": "brandnewpass9", "confirm": "brandnewpass9"})
        self.assertIn(b"password has been changed", r.data)
        u = self.user()
        self.assertTrue(u.check_password("brandnewpass9"))
        self.assertFalse(u.check_password("supersecret1"))
        self.assertNotEqual(u.password_hash, "brandnewpass9")
        self.c.post("/logout")
        self.assertEqual(self.c.post("/login", data={"email": "buyer@example.com", "password": "brandnewpass9"}).status_code, 302)

    def test_password_change_validation(self):
        base = {"current_password": "supersecret1", "new_password": "brandnewpass9", "confirm": "brandnewpass9"}
        for bad in [{"current_password": "nope12345"}, {"new_password": "short", "confirm": "short"},
                    {"confirm": "different123"}, {"new_password": "supersecret1", "confirm": "supersecret1"}]:
            self.c.post("/account/settings/password", data={**base, **bad})
            self.assertTrue(self.user().check_password("supersecret1"), bad)

    def test_wrong_current_password_is_throttled(self):
        for _ in range(5):
            self.c.post("/account/settings/password", data={"current_password": "wrongwrong", "new_password": "brandnewpass9",
                                                            "confirm": "brandnewpass9"})
        r = self.c.post("/account/settings/password", follow_redirects=True,
                        data={"current_password": "supersecret1", "new_password": "brandnewpass9", "confirm": "brandnewpass9"})
        self.assertIn(b"Too many wrong passwords", r.data)
        self.assertTrue(self.user().check_password("supersecret1"))

    def test_admin_can_change_own_email_and_password(self):
        admin = self.make_admin()
        admin.post("/account/settings/profile", data={"name": "Ram", "email": "ram.new@example.com", "phone": "",
                                                       "current_password": "adminpass123"})
        admin.post("/account/settings/password", data={"current_password": "adminpass123", "new_password": "evenbetter123",
                                                        "confirm": "evenbetter123"})
        u = User.query.filter_by(email="ram.new@example.com").one()
        self.assertEqual(u.role, "admin")
        self.assertTrue(u.check_password("evenbetter123"))
        self.assertEqual(admin.get("/admin/").status_code, 200)  # still logged in and still admin

    def test_cli_reset_password(self):
        runner = self.app.test_cli_runner()
        r = runner.invoke(args=["reset-password", "--email", "Buyer@Example.com", "--password", "resetpass999"])
        self.assertEqual(r.exit_code, 0, r.output)
        db.session.expire_all()
        self.assertTrue(self.user().check_password("resetpass999"))
        r = runner.invoke(args=["reset-password", "--email", "ghost@example.com", "--password", "resetpass999"])
        self.assertNotEqual(r.exit_code, 0)
        r = runner.invoke(args=["reset-password", "--email", "buyer@example.com", "--password", "short"])
        self.assertNotEqual(r.exit_code, 0)
        self.assertTrue(self.user().check_password("resetpass999"))
