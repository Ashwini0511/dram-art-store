import re

from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField
from wtforms.validators import DataRequired, Email, Length, StopValidation, ValidationError


def _strip(value):
    """Trim stray spaces (common when pasting an email address)."""
    return value.strip() if isinstance(value, str) else value


class NewsletterForm(FlaskForm):
    email = StringField("Email", filters=[_strip], validators=[DataRequired(), Length(max=190), Email()])


class ContactForm(FlaskForm):
    """The wireframe has one 'Email or phone' field, so accept either."""
    name = StringField("Name", validators=[DataRequired(), Length(max=120)])
    email = StringField("Email or phone", validators=[DataRequired(), Length(max=190)])
    subject = StringField("Subject", validators=[Length(max=200)])
    message = TextAreaField("Message", validators=[DataRequired(), Length(min=3, max=4000)])

    def validate_email(self, field):
        value = (field.data or "").strip()
        if "@" in value:
            try:
                Email()(self, field)
            except ValidationError:
                raise ValidationError("Please enter a valid email address.")
        elif not re.fullmatch(r"\+?[\d\s\-()]{7,20}", value):
            raise ValidationError("Enter a valid email address or phone number.")


# ---------------------------------------------------------------- Phase D
from datetime import date  # noqa: E402

from wtforms import BooleanField, DateField, PasswordField, SelectField  # noqa: E402
from wtforms.validators import AnyOf, EqualTo, Optional, Regexp  # noqa: E402

from config import Config  # noqa: E402

PHONE_RE = r"^\+?[\d\s\-()]{7,20}$"


class LoginForm(FlaskForm):
    email = StringField("Email", filters=[_strip], validators=[DataRequired(), Length(max=190), Email()])
    password = PasswordField("Password", validators=[DataRequired(), Length(max=128)])


class RegisterForm(FlaskForm):
    name = StringField("Your name", validators=[DataRequired(), Length(max=120)])
    email = StringField("Email", filters=[_strip], validators=[DataRequired(), Length(max=190), Email()])
    phone = StringField("Mobile (optional)", validators=[Optional(), Regexp(PHONE_RE, message="Enter a valid phone number.")])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=8, max=128,
                             message="Use at least 8 characters.")])
    confirm = PasswordField("Confirm password", validators=[DataRequired(), EqualTo("password", message="Passwords don't match.")])


class BriefForm(FlaskForm):
    service = StringField("Service", validators=[DataRequired(), Length(max=80)])
    idea = TextAreaField("Your idea", validators=[DataRequired(), Length(min=10, max=2000,
                         message="Tell Ram a little more (at least 10 characters).")])
    size = StringField("Size", validators=[Optional(), AnyOf(list(Config.CUSTOM_SIZE_MULTIPLIER), message="Choose one of the sizes.")])
    people = StringField("People", validators=[Optional(), AnyOf(list(Config.CUSTOM_PEOPLE_MULTIPLIER),
                         message="Choose how many people.")])
    needed_by = DateField("Needed by", format="%Y-%m-%d", validators=[Optional()])
    whatsapp = StringField("WhatsApp", validators=[DataRequired(), Regexp(PHONE_RE, message="Enter a valid WhatsApp number.")])

    def validate_needed_by(self, field):
        if field.data and field.data < date.today():
            raise ValidationError("Pick a date in the future.")


def _text(value):
    return (value or "").strip()


def _needed_for_courier(message):
    """Required for courier delivery; may be left blank when picking up at the studio."""
    def check(form, field):
        if field.data:
            return
        field.errors[:] = []
        if form.delivery_method.data == "pickup":
            raise StopValidation()
        raise StopValidation(message)
    return check


class CheckoutForm(FlaskForm):
    email = StringField("Email", filters=[_strip], validators=[DataRequired(), Length(max=190), Email()])
    phone = StringField("Mobile", validators=[DataRequired(), Regexp(PHONE_RE, message="Enter a valid mobile number.")])
    whatsapp_updates = BooleanField("Send order updates on WhatsApp", default=True)
    address = TextAreaField("Address", default="", filters=[_text], validators=[
        _needed_for_courier("Please enter your full address."),
        Length(min=8, max=400, message="Please enter your full address.")])
    pin_code = StringField("PIN code", default="", filters=[_text], validators=[
        _needed_for_courier("Please enter your PIN code."),
        Regexp(r"^\d{6}$", message="PIN code must be 6 digits.")])
    delivery_method = SelectField("Delivery", choices=[("courier", "Insured courier"), ("pickup", "Pick up at Pune studio")],
                                  default="courier")
    gift_wrap = BooleanField("Gift wrap")
    payment_method = SelectField("Payment", choices=[("UPI", "UPI"), ("Card", "Card"), ("Net banking", "Net banking"),
                                                     ("Wallet", "Wallet")], default="UPI")


class MessageForm(FlaskForm):
    body = TextAreaField("Message", validators=[DataRequired(), Length(max=1000)])


class ChangeRequestForm(FlaskForm):
    note = TextAreaField("What should change?", validators=[DataRequired(), Length(min=3, max=1000,
                         message="Please describe the change (at least 3 characters).")])


# ---------------------------------------------------------------- admin
from wtforms import DecimalField, IntegerField  # noqa: E402
from wtforms.validators import NumberRange  # noqa: E402

MEDIUM_CHOICES = ["Acrylic", "Watercolour", "Pencil", "Gold leaf", "Digital", "Concept art", "Mixed media"]


class PaintingForm(FlaskForm):
    title = StringField("Title", validators=[DataRequired(), Length(max=160)])
    slug = StringField("URL slug (optional)", validators=[Optional(), Length(max=180), Regexp(r"^[a-z0-9-]+$", message="Slug: lowercase letters, numbers and dashes only.")])
    description = TextAreaField("Description", validators=[Optional(), Length(max=4000)])
    story = TextAreaField("Story behind it", validators=[Optional(), Length(max=4000)])
    price = DecimalField("Price (₹)", places=2, validators=[DataRequired(), NumberRange(min=1, max=10_000_000)])
    category_id = SelectField("Category", coerce=int, choices=[])
    medium = StringField("Medium", validators=[DataRequired(), Length(max=60)])
    material = StringField("Material", validators=[Optional(), Length(max=120)])
    dimensions = StringField("Dimensions", validators=[Optional(), Length(max=60)])
    size_bucket = SelectField("Size bucket", choices=[("", "—"), ("small", "Small · up to 16 in"), ("medium", "Medium · 16–30 in"), ("large", "Large · 30 in +")], validators=[Optional()])
    colour_mood = SelectField("Colour mood", choices=[("", "—"), ("navy", "Navy"), ("gold", "Gold"), ("terracotta", "Terracotta"), ("teal", "Teal"), ("purple", "Purple"), ("stone", "Stone")], validators=[Optional()])
    subject = SelectField("Subject", choices=[("", "—"), ("Spiritual", "Spiritual"), ("Landscape", "Landscape"), ("Portrait", "Portrait"), ("Fantasy", "Fantasy")], validators=[Optional()])
    listing_type = SelectField("Type", choices=[("original", "Original"), ("made_to_order", "Made to order"), ("digital", "Digital")])
    badge = SelectField("Badge", choices=[("", "None"), ("New", "New"), ("Made to order", "Made to order")], validators=[Optional()])
    stock_quantity = IntegerField("Stock", validators=[NumberRange(min=0, max=100000)], default=1)
    is_featured = BooleanField("Featured on the home page")
    is_published = BooleanField("Published (visible in the shop)", default=True)


class CategoryForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(max=80)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=1000)])


class OrderUpdateForm(FlaskForm):
    order_status = SelectField("Status", choices=[("placed", "Placed"), ("processing", "Processing"), ("shipped", "Shipped"),
                                                  ("delivered", "Delivered"), ("cancelled", "Cancelled")])
    tracking_ref = StringField("Tracking number", validators=[Optional(), Length(max=120)])
    expected_delivery = DateField("Expected delivery", format="%Y-%m-%d", validators=[Optional()])


class ConfirmBriefForm(FlaskForm):
    price = DecimalField("Confirmed price (₹)", places=2, validators=[DataRequired(), NumberRange(min=1, max=10_000_000)])


class SketchNoteForm(FlaskForm):
    note = TextAreaField("Note to the customer", validators=[Optional(), Length(max=500)])


class CouponForm(FlaskForm):
    code = StringField("Code", validators=[DataRequired(), Length(max=40), Regexp(r"^[A-Za-z0-9_-]+$", message="Letters, numbers, - and _ only.")])
    kind = SelectField("Type", choices=[("percent", "Percent off"), ("flat", "Flat ₹ off")])
    value = DecimalField("Value", places=2, validators=[DataRequired(), NumberRange(min=0.01, max=1000000)])


# ---------------------------------------------------------------- account settings
class ProfileForm(FlaskForm):
    name = StringField("Your name", validators=[DataRequired(), Length(max=120)])
    email = StringField("Email", filters=[_strip], validators=[DataRequired(), Length(max=190), Email()])
    phone = StringField("Mobile (optional)", validators=[Optional(), Regexp(PHONE_RE, message="Enter a valid phone number.")])
    current_password = PasswordField("Current password (needed only to change your email)", validators=[Optional(), Length(max=128)])


class PasswordChangeForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired(), Length(max=128)])
    new_password = PasswordField("New password", validators=[DataRequired(), Length(min=8, max=128, message="Use at least 8 characters.")])
    confirm = PasswordField("Confirm new password", validators=[DataRequired(), EqualTo("new_password", message="Passwords don't match.")])
