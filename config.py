import os
import tempfile
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key"
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or f"sqlite:///{BASE_DIR / 'dram.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"

    # Point these at persistent storage on hosts whose app folder is replaced on every deploy.
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER") or str(BASE_DIR / "uploads")  # public artwork images
    PRIVATE_UPLOAD_FOLDER = os.environ.get("PRIVATE_UPLOAD_FOLDER") or str(BASE_DIR / "private_uploads")  # customer files, served only to owner/admin
    LOG_TO_STDOUT = os.environ.get("LOG_TO_STDOUT", "false").lower() == "true"  # for hosts that collect console output
    MAX_CONTENT_LENGTH = 40 * 1024 * 1024  # whole request (10 reference photos)
    MAX_IMAGE_BYTES = 6 * 1024 * 1024  # per image
    MAX_REFERENCE_PHOTOS = 10
    MAX_GALLERY_IMAGES = 6  # extra views per painting, shown as thumbnails
    ALLOWED_VIDEO_EXTENSIONS = {"mp4", "webm"}
    MAX_VIDEO_BYTES = 30 * 1024 * 1024

    # ---- contact details and links. Empty = the page keeps its placeholder text.
    CONTACT_WHATSAPP = os.environ.get("CONTACT_WHATSAPP", "")  # with country code, e.g. +91 90000 00000
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "")
    INSTAGRAM_URL = os.environ.get("INSTAGRAM_URL") or "https://www.instagram.com/rambdeshmukh/"
    LINKEDIN_URL = os.environ.get("LINKEDIN_URL") or "https://www.linkedin.com/"
    YOUTUBE_URL = os.environ.get("YOUTUBE_URL") or "https://www.youtube.com/"
    STUDIO_VIDEO_URL = os.environ.get("STUDIO_VIDEO_URL", "")  # "Watch him paint"
    ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

    PAYMENT_MODE = os.environ.get("PAYMENT_MODE", "mock")  # mock | razorpay
    RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    # Mock payments let ANYONE mark an order paid. Only honoured in debug/testing unless forced on.
    ALLOW_MOCK_PAYMENTS = os.environ.get("ALLOW_MOCK_PAYMENTS", "false").lower() == "true"

    # ---- business rules (PLACEHOLDERS: confirm each with Ram) ----
    GIFT_WRAP_PRICE = 300
    CUSTOM_SIZE_MULTIPLIER = {"12x16": 1.0, "20x30": 2.0, "custom": None}  # None = price on request
    CUSTOM_PEOPLE_MULTIPLIER = {"1": 1.0, "2-3": 1.3, "4+": 1.6}
    CUSTOM_TOKEN_PERCENT = 0.20
    CUSTOM_TOKEN_MIN = 500
    SKETCH_REVISIONS = 2  # included sketch revisions (Services page promises 2)
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "false").lower() == "true"  # set when behind nginx etc.
    LOGIN_MAX_FAILURES = 5  # per email + IP ...
    LOGIN_LOCKOUT_MINUTES = 15  # ... within this window
    LOGIN_MAX_FAILURES_PER_IP = 30  # ... or this many from one IP across any emails
    RATE_LIMITS_ENABLED = True  # caps on the public forms (contact, newsletter, sign-up, coupons)
    DISPLAY_UTC_OFFSET_MINUTES = 330  # India Standard Time
    ENQUIRY_RETENTION_DAYS = 365  # contact enquiries are kept this long (see the privacy policy)
    ORDER_RETENTION_DAYS = 2922  # order records keep personal details this long (8 years)
    PENDING_ORDER_MINUTES = 30  # unpaid orders release their reserved stock after this long

    # Shown in the ticker strip (wireframe placeholders [N], [X])
    CUSTOM_SLOTS_THIS_MONTH = 4
    FREE_SHIPPING_THRESHOLD = 5000
    SHIPPING_FLAT = 250
    GST_RATE = 0.12


class TestConfig(Config):
    TESTING = True
    # Set TEST_DATABASE_URL to run the suite against MySQL. The database is WIPED, so use an empty,
    # dedicated one (its name must contain "test").
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL") or "sqlite:///:memory:"
    WTF_CSRF_ENABLED = False
    RATE_LIMITS_ENABLED = False
    SECRET_KEY = "test"
    PRIVATE_UPLOAD_FOLDER = os.path.join(tempfile.gettempdir(), "dram_test_private")
    UPLOAD_FOLDER = os.path.join(tempfile.gettempdir(), "dram_test_public")
    RAZORPAY_WEBHOOK_SECRET = "whsec_test"


_test_uri = TestConfig.SQLALCHEMY_DATABASE_URI
if not _test_uri.startswith("sqlite") and "test" not in _test_uri.rsplit("/", 1)[-1].split("?")[0].lower():
    raise RuntimeError("TEST_DATABASE_URL must point at a dedicated database whose name contains 'test' "
                       "(the test suite drops all tables).")
