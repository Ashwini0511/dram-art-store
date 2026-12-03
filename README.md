# D.Ram: artist portfolio & painting store

A Flask website for **Ram Deshmukh**, built from the supplied wireframes. Visitors can browse and buy original paintings, commission custom ones (with a token-then-balance payment and a sketch-approval workflow), read the journal, and contact the artist. Ram manages everything from an admin panel.

Stack: Python 3, Flask, Flask-SQLAlchemy, Flask-Login, Flask-WTF, Flask-Migrate, Jinja2, plain HTML/CSS/JavaScript. SQLite for local work, MySQL for production, Razorpay for payments.

---

## 1. Quick start (local, SQLite)

You need Python 3.10 or newer (developed and tested on 3.14).

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python -m flask --app run.py db upgrade
python -m flask --app run.py seed
python -m flask --app run.py create-admin
python run.py
```

**macOS / Linux**
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m flask --app run.py db upgrade
python -m flask --app run.py seed
python -m flask --app run.py create-admin
python run.py
```

Open http://127.0.0.1:5000. The admin panel is at http://127.0.0.1:5000/admin (log in with the admin account you just created).

What each command does:

| Command | Purpose |
|---|---|
| `db upgrade` | Creates all tables from the migration in `migrations/`. |
| `seed` | Loads **sample** paintings, services, journal posts, FAQs and a coupon (`WELCOME10`) so the pages aren't empty. `seed --force` wipes and reloads the catalogue/content tables. Do not run on a live site. |
| `create-admin` | Creates (or promotes) an admin user; prompts for the password. |
| `reset-password` | Sets a new password for any user by email (use when someone forgets theirs; there is no email-based reset). |

Without a `.env`, the app still runs locally (insecure development secret key, SQLite file `dram.db`, mock payments). A `.env` is required for anything real.

---

## 2. Configuration (`.env`)

Copy `.env.example` to `.env`. It documents every variable. The important ones:

| Variable | Notes |
|---|---|
| `FLASK_ENV` | `development` locally, `production` live. In production the app **refuses to start** without a real `SECRET_KEY`. |
| `SECRET_KEY` | Long random string: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | Leave unset for SQLite. MySQL example below. |
| `PAYMENT_MODE` | `mock` (development only) or `razorpay`. |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | From the Razorpay dashboard. |
| `ALLOW_MOCK_PAYMENTS` | Keep `false` on a live site. Mock payments let anyone mark an order paid, so they only work in debug mode unless this is forced on. |
| `SESSION_COOKIE_SECURE` | Set `true` once the site is on HTTPS. |
| `TRUST_PROXY` | Set `true` only behind a reverse proxy (nginx, etc.). |

Business rules that Ram should confirm are at the top of `config.py` (not in `.env`): GST rate, shipping charge and free-shipping threshold, gift-wrap price, custom-painting size/people multipliers, token percentage and minimum, included sketch revisions, how long unpaid orders hold stock, login lockout, and the "slots this month" number in the ticker.

---

## 3. MySQL (production)

```sql
CREATE DATABASE dram CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'dram_user'@'localhost' IDENTIFIED BY 'a-strong-password';
GRANT ALL PRIVILEGES ON dram.* TO 'dram_user'@'localhost';
```

In `.env`:
```
DATABASE_URL=mysql+pymysql://dram_user:a-strong-password@localhost:3306/dram?charset=utf8mb4
```
Then `python -m flask --app run.py db upgrade`. Requires MySQL 8.0.16+ (the schema uses CHECK constraints). Use a password without `@`, `:` or `/` (or URL-encode it).

> **Verification status:** the migration was compiled to MySQL SQL offline and the whole test suite passes on SQLite, but it has **not been executed against a live MySQL server**. Before launch, run the tests against a scratch MySQL database (section 6), which is the one thing left to prove.

---

## 4. Payments (Razorpay)

Development uses the **mock** gateway (a clearly labelled panel with "Simulate successful / failed payment"). Nothing is charged. **Real payments are not verified until you test them with your own Razorpay account.**

To go live:
1. Create a Razorpay account and generate **test** keys first. Put them in `.env`, set `PAYMENT_MODE=razorpay`.
2. In the Razorpay dashboard > Webhooks, add `https://YOUR-DOMAIN/webhooks/razorpay`, choose the events `payment.captured`, `order.paid` and `payment.failed`, and copy the secret into `RAZORPAY_WEBHOOK_SECRET`. (Razorpay needs a public HTTPS address; use a tunnel such as ngrok when testing locally.)
3. Test the full flow with Razorpay's test cards/UPI: a successful payment, a failed one, and closing the window after paying (the webhook should still mark the order paid).
4. Only then switch to live keys.

How it protects you: the order is created on the server; the browser's "success" message is never trusted; the server checks Razorpay's signature before marking an order paid; the webhook is signature- and amount-checked and safe to receive twice; stock is reserved when checkout starts and released if payment fails, is cancelled, or isn't completed within 30 minutes. A payment that arrives after stock was lost is flagged **needs_review** on the admin dashboard for a manual refund.

Refunds are issued from the Razorpay dashboard (there is no refund button in the admin).

---

## 5. Running in production

Run behind HTTPS with a real WSGI server and a reverse proxy.

```bash
pip install waitress            # Windows, or: pip install gunicorn  (Linux/macOS)
waitress-serve --listen=127.0.0.1:8000 wsgi:app
# gunicorn -w 3 -b 127.0.0.1:8000 wsgi:app
```
Set `FLASK_ENV=production`, a real `SECRET_KEY`, `SESSION_COOKIE_SECURE=true`, `TRUST_PROXY=true` (behind nginx), and `PAYMENT_MODE=razorpay`. Do **not** use `python run.py` (the debug server) on a live site, and do not run `seed` there.

**Back up three things:** the database, the `uploads/` folder (painting images) and the `private_uploads/` folder (customers' reference photos and sketches). Logs are in `logs/app.log`.

Static files are served by Flask; for heavier traffic let nginx serve `/static/` and `/uploads/`. Customer files in `private_uploads/` must **never** be exposed directly: they're served only through the logged-in, owner-checked route.

---

**Updating an existing install:** back up the database, then run `pip install -r requirements.txt` and `python -m flask --app run.py db upgrade`.

**Built-in protections:** wrong-password lockout (per account and per IP), per-IP limits on the contact, newsletter, sign-up and coupon forms (`429` page), sessions that end when a password changes, and same-site-only redirects. The limits are held in memory, per server process. `wsgi.py` assumes production and refuses to start without a real `SECRET_KEY`. Times are stored in UTC and shown in India time (`DISPLAY_UTC_OFFSET_MINUTES` in `config.py`).

---

## 6. Tests

```powershell
python -m unittest discover -s tests -t .
```

141 tests cover security and stock regressions, a junk-input sweep of every route, product galleries and video, contact and checkout validation, error handling, shop filtering, the bag and pricing maths, auth, uploads, stock reservation, the Razorpay signature and webhook handling, the whole custom-painting lifecycle, admin permissions (including a test that every admin route rejects anonymous users), and a crawler that follows every link and image on every page as guest, customer and admin.

To run the suite against MySQL, create an **empty, dedicated** database whose name contains `test` (the suite drops all tables in it):
```powershell
$env:TEST_DATABASE_URL = "mysql+pymysql://dram_user:pw@localhost:3306/dram_test?charset=utf8mb4"
python -m unittest discover -s tests -t .
```

---

## 7. Project layout

```
app/
  __init__.py        app factory, security headers, error pages
  models.py          all database tables
  forms.py           Flask-WTF forms (server-side validation)
  cli.py             `seed` and `create-admin`
  routes/            main, shop, journal, auth, cart, custom, checkout, account, admin
  services/          business logic kept out of routes: catalog, cart, pricing, orders,
                     commissions, payments, uploads, wishlist, throttle, art (placeholder images)
  templates/         base, components/ (ticker, header, navigation, footer, macros incl. product card),
                     per-page folders, admin/
  static/            css/ (tokens, base, components, pages, flow, admin), js/
migrations/          database migrations
tests/               automated tests
config.py  run.py  wsgi.py  requirements.txt  .env.example
```

Anyone signed in can change their name, phone, email and password at `/account/settings` (changing the email or password asks for the current password). Admins reach it from "My account" in the admin sidebar.

Pages: Home, Shop (filters/search/sort/pagination), Product, Services, Portfolio, Journal (+ articles), About/contact, Customise a painting, Bag, Checkout, My orders (sketch review, messages, balance payment), shipping/terms/gift-card pages, and the admin panel (dashboard, paintings, categories, inventory, orders, custom paintings, coupons, inquiries).

---

## 7b. Matching the wireframes (visual fidelity)

The look is tuned to the supplied wireframes at a 1440px-wide screen. `app/static/css/fidelity.css` is loaded last and holds the measured sizes, spacing and colours (content is 1280px wide with 80px side margins; palette `#F6F1E7` background, `#141A33` navy, `#B4532A` terracotta, `#C9973A` gold). Each section lists the wireframe measurement it came from. At 1440px every page's total height matches its wireframe to within about 6px (most within 1-2px), and individual sections line up to roughly 1-3px. If you change a desktop size, change it there. Everything below 1440px lives in `app/static/css/responsive.css` (loaded after it; breakpoints at 1439, 1200, 1100, 1000, 960, 760 and 520px). It was checked in Edge at 1440, 1280, 1024, 768 and 375px. On small screens the navigation becomes a menu button (1000px and below) and the Shop filters fold behind a "Filters" button (960px and below).

Re-seeding (`python -m flask --app run.py seed --force`) applies the portfolio image proportions and the Journal ordering used for the comparison; it only affects the sample content.

## 8. Content still to be supplied (placeholders)

The site is complete but ships with **sample/placeholder content**. Replace before launch:

- **Images:** every artwork is a generated, labelled "PLACEHOLDER ART". Upload real images per painting in *Admin > Paintings*. Put Ram's photo at `app/static/img/ram.jpg` (shown on Home, About and the Journal). Portfolio, Journal and Services images are placeholders and currently have no admin screen (they live in the database; see limitations).
- **Prices:** the seeded paintings and the `from ₹` service prices are invented. Edit in the admin (paintings) or `app/cli.py` seed data (services) before the first real seed.
- **Wireframe brackets left as-is:** `[4.9] from [40]+ buyers` (Home), `[N] paintings in homes`, `[+91 number]`, `[hello@domain]`, the biography, journey timeline years, testimonials, FAQ answers (Services), Journal excerpts, shipping/returns/terms text, and the story behind each painting.
- **Invented numbers to confirm:** "14k followers", the 4 custom slots this month, ₹5,000 free-shipping threshold, 12% GST, ₹250 shipping, ₹300 gift wrap, and the custom-painting pricing rules (all in `config.py`).
- **Contact details and links:** set `CONTACT_WHATSAPP`, `CONTACT_EMAIL`, `INSTAGRAM_URL`, `LINKEDIN_URL`, `YOUTUBE_URL` and `STUDIO_VIDEO_URL` in `.env`, then restart. Until then the About page shows the bracket placeholders, the WhatsApp buttons open the contact form, LinkedIn/YouTube go to the platforms' home pages, Instagram goes to `@rambdeshmukh` (the handle on the wireframe) and "Watch him paint" opens the About page.
- **Product galleries and videos:** upload up to 6 extra images (6 MB each) and one MP4/WebM video (30 MB) per painting in *Admin > Paintings*. Behind nginx, set `client_max_body_size 40m`.

---

## 9. Known limitations

- **Digital paintings:** an order is recorded, but no file download is delivered yet.
- **"See it on your wall" (AR)** on the product page is visual only: the QR square and the room chips do nothing. It needs 3D/AR assets or a service that hasn't been chosen.
- **No emails or WhatsApp notifications.** Ram must watch the dashboard (nav badges show new inquiries and custom paintings waiting on him). Customers see order updates when they sign in.
- **Journal articles, portfolio, services, FAQs and testimonials** are not editable in the admin; change them in the database or seed file.
- **Coupons have no usage limit or expiry.** A flat-value code sent as a gift card can be reused until you switch it off in *Admin > Coupons*.
- **No self-service password reset** (use `reset-password` on the command line) and no email verification at sign-up.
- **No automatic refunds**, and no admin action to decline a custom brief (refund the token in Razorpay).
- **PIN-code lookup** (auto-filling the city) is not built; the PIN is only checked for 6 digits.
- **Account pages** show orders, wishlist, account settings (name, phone, email, password) and log-out. Saved addresses and downloadable certificates from the wireframe are not built.
- Login lockout is per server process (fine for one process; use a shared store such as Redis if you run several).
- Frame choice (Black/Teak) is recorded on the order but has no price.

---

## 10. Troubleshooting

- **`ModuleNotFoundError: pkg_resources`** when using Razorpay: install with `pip install -r requirements.txt` (it pins `setuptools<81`).
- **MySQL "cryptography package is required":** same fix, `pip install -r requirements.txt`.
- **"Payments are not configured" at checkout:** `PAYMENT_MODE=razorpay` needs the keys; `mock` only works in debug mode.
- **`SECRET_KEY must be set`** on startup: you set `FLASK_ENV=production` without a key.
- **A painting shows "Sold" right after someone started checkout:** its stock is reserved for up to 30 minutes, or until they pay or cancel.
- **Uploads fail:** images must be JPG, PNG or WebP, up to 6 MB each (10 reference photos per custom painting).
