"""All money maths. Decimal throughout; amounts are rupees, rounded to 2 places."""
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from flask import current_app

TWO = Decimal("0.01")


def money(value):
    return Decimal(str(value)).quantize(TWO, rounding=ROUND_HALF_UP)


def to_paise(value):
    return int((money(value) * 100).to_integral_value())


# ---------------------------------------------------------------- custom commissions
def commission_quote(service, size, people):
    """Returns (estimated_total or None for 'on request', token_amount)."""
    cfg = current_app.config
    base = Decimal(str(service.from_price or 0))
    people_mult = Decimal(str(cfg["CUSTOM_PEOPLE_MULTIPLIER"].get(people, 1.0)))
    size_mult = Decimal("1")
    if service.slug == "physical-painting":
        raw = cfg["CUSTOM_SIZE_MULTIPLIER"].get(size, 1.0)
        if raw is None:
            token = max(Decimal(cfg["CUSTOM_TOKEN_MIN"]), money(base * Decimal(str(cfg["CUSTOM_TOKEN_PERCENT"]))))
            return None, money(token)
        size_mult = Decimal(str(raw))
    estimate = (base * size_mult * people_mult).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    token = max(Decimal(cfg["CUSTOM_TOKEN_MIN"]), estimate * Decimal(str(cfg["CUSTOM_TOKEN_PERCENT"])))
    return money(estimate), money(min(token, estimate))


def balance_due(commission):
    """What the customer still owes on a custom painting (never negative); None if no price yet."""
    price = commission.final_price if commission.final_price is not None else commission.estimated_total
    if price is None:
        return None
    return max(Decimal("0.00"), money(price) - money(commission.token_amount or 0))


def balance_totals(commission, delivery="courier"):
    cfg = current_app.config
    balance = balance_due(commission) or Decimal("0.00")
    t = Totals()
    t.items_subtotal = money(balance)
    t.needs_shipping = commission.service.slug != "digital-painting"
    if t.needs_shipping and delivery != "pickup" and balance < Decimal(cfg["FREE_SHIPPING_THRESHOLD"]):
        t.shipping = money(cfg["SHIPPING_FLAT"])
    t.total = money(t.items_subtotal + t.shipping)
    rate = Decimal(str(cfg["GST_RATE"]))
    t.gst_included = money(t.total * rate / (1 + rate))
    return t


# ---------------------------------------------------------------- cart totals
@dataclass
class Totals:
    items_subtotal: Decimal = Decimal("0.00")  # paintings + commission tokens
    discount: Decimal = Decimal("0.00")
    shipping: Decimal = Decimal("0.00")
    gift_wrap: Decimal = Decimal("0.00")
    total: Decimal = Decimal("0.00")  # "Pay now"
    gst_included: Decimal = Decimal("0.00")
    balance_due: Decimal = Decimal("0.00")  # commission balances payable after approval
    balance_unknown: bool = False  # a custom-size commission has no estimate yet
    needs_shipping: bool = False
    coupon_code: str = ""
    notes: list = field(default_factory=list)


def compute(lines, delivery="courier", gift_wrap=False, coupon=None):
    cfg = current_app.config
    paintings = sum((l.total for l in lines if l.kind == "painting"), Decimal("0"))
    tokens = sum((l.total for l in lines if l.kind == "commission"), Decimal("0"))
    t = Totals()
    t.items_subtotal = money(paintings + tokens)

    if coupon and coupon.active and paintings > 0:
        raw = paintings * Decimal(coupon.value) / 100 if coupon.kind == "percent" else Decimal(coupon.value)
        t.discount = money(min(raw, paintings))
        t.coupon_code = coupon.code

    t.needs_shipping = any(l.kind == "painting" and l.painting.medium != "Digital" for l in lines)
    after_discount = paintings - t.discount
    if t.needs_shipping and delivery != "pickup":
        t.shipping = Decimal("0.00") if after_discount >= Decimal(cfg["FREE_SHIPPING_THRESHOLD"]) \
            else money(cfg["SHIPPING_FLAT"])
    if gift_wrap and t.needs_shipping:
        t.gift_wrap = money(cfg["GIFT_WRAP_PRICE"])

    t.total = money(t.items_subtotal - t.discount + t.shipping + t.gift_wrap)
    rate = Decimal(str(cfg["GST_RATE"]))
    t.gst_included = money(t.total * rate / (1 + rate))

    for l in lines:
        if l.kind == "commission":
            est = l.commission.estimated_total
            if est is None:
                t.balance_unknown = True
            else:
                t.balance_due += money(est) - money(l.commission.token_amount)
    t.balance_due = money(t.balance_due)
    return t
