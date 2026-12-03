"""Follow every internal link and image on every page, as a guest, a customer and the admin.
Fails on any broken link, missing image, server error, or placeholder '#' link."""
import html
import io
import re
from urllib.parse import urlparse

from app.extensions import db
from app.models import User
from tests.test_phase_d import ADDRESS, PNG
from tests.test_phase_e import BRIEF, E

LINK_RE = re.compile(r'(?:href|src)="(/[^"]*)"')
SKIP = ("/logout", "/static/")  # logout is POST-only; static files are checked separately


class CrawlTests(E):
    def crawl(self, client, start="/", allow_redirect=("/login", "/cart", "/shop", "/account")):
        seen, queue, problems, pages = set(), [start], [], 0
        while queue and pages < 250:
            url = queue.pop(0)
            path = urlparse(url).path
            if url in seen or path.startswith(SKIP[0]):
                continue
            seen.add(url)
            r = client.get(url)
            pages += 1
            if r.status_code in (301, 302, 308):
                if not any(urlparse(r.headers["Location"]).path.startswith(a) for a in allow_redirect):
                    problems.append(f"{url} -> redirect to {r.headers['Location']}")
                else:
                    queue.append(r.headers["Location"])
                continue
            if r.status_code != 200:
                problems.append(f"{url} -> {r.status_code}")
                continue
            if r.mimetype != "text/html":
                continue
            body = r.get_data(as_text=True)
            if 'href="#"' in body:
                problems.append(f"{url} has a dead href=\"#\" link")
            for raw in LINK_RE.findall(body):
                target = html.unescape(raw).split("#")[0]
                if target and target not in seen:
                    queue.append(target)
        self.assertGreater(pages, 10)
        return problems, pages

    def test_guest_site_has_no_broken_links(self):
        problems, pages = self.crawl(self.c)
        self.assertEqual(problems, [], problems)

    def test_static_assets_exist(self):
        r = self.c.get("/")
        for ref in set(re.findall(r'(?:href|src)="(/static/[^"?]+)', r.get_data(as_text=True))):
            self.assertEqual(self.c.get(ref).status_code, 200, ref)
        for ref in ("/static/js/brief.js", "/static/js/checkout.js", "/static/js/pay.js", "/static/css/admin.css",
                    "/static/css/flow.css"):
            self.assertEqual(self.c.get(ref).status_code, 200, ref)

    def test_customer_site_has_no_broken_links(self):
        self.register()
        self.add("shiva-blue-hour")
        self.c.post("/custom/", data=BRIEF, content_type="multipart/form-data")
        self.c.post("/checkout/", data=ADDRESS)
        self.pay_mock(self.c)
        self.add("monsoon-ghats")  # something left in the bag
        self.c.post("/shop/wishlist/1/toggle")
        problems, pages = self.crawl(self.c, "/account/orders")
        problems += self.crawl(self.c, "/cart/")[0] + self.crawl(self.c, "/shop/wishlist")[0]
        self.assertEqual(problems, [], problems)

    def test_admin_site_has_no_broken_links(self):
        self.register(email="cust@example.com", name="Cust")
        self.c.post("/custom/", data=BRIEF, content_type="multipart/form-data")
        self.c.post("/checkout/", data=ADDRESS)
        self.pay_mock(self.c)
        self.c.post("/contact", data={"name": "M", "email": "m@example.com", "message": "Hello Ram"})
        admin = self.make_admin()
        problems, pages = self.crawl(admin, "/admin/", allow_redirect=("/admin",))
        self.assertEqual(problems, [], problems)
        self.assertGreater(pages, 15)

    def test_no_python_import_errors(self):
        import importlib
        import pkgutil

        import app as pkg
        for mod in pkgutil.walk_packages(pkg.__path__, "app."):
            importlib.import_module(mod.name)
