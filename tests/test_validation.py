from datetime import date, datetime
from decimal import Decimal

import pytest

from wakou_transfer.config import CarrierFieldLimits
from wakou_transfer.domain import Address, Carrier, LineItem, Money, ShippingOrder
from wakou_transfer.validation import (
    Severity,
    normalize_phone,
    normalize_postal_code,
    validate_address,
    validate_sales_order,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("001-0001", "0010001"), ("００１ー０００１", "0010001")],
)
def test_postal_code_normalization_preserves_leading_zero(raw: str, expected: str) -> None:
    assert normalize_postal_code(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("090-1234-5678", "09012345678"), ("＋８１ ９０－１２３４－５６７８", "09012345678")],
)
def test_phone_normalization(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


def test_validation_returns_order_field_reason_and_severity() -> None:
    address = Address(name="", postal_code="123", address1="", phone="abc")
    issues = validate_address("00001", address, Carrier.YAMATO, CarrierFieldLimits())
    assert {issue.field for issue in issues} >= {"name", "postal_code", "address", "phone"}
    assert all(issue.order_number == "00001" and issue.reason for issue in issues)
    assert all(issue.severity is Severity.ERROR for issue in issues)


def test_validation_detects_length_and_cp932_errors() -> None:
    limits = CarrierFieldLimits(name=3, address=5, phone=15)
    address = Address(
        name="長すぎる名前", postal_code="0010001", address1="北海道札幌市😀", phone="09012345678"
    )
    issues = validate_address("1", address, Carrier.SAGAWA, limits)
    assert {(issue.field, issue.code) for issue in issues} >= {
        ("name", "too_long"),
        ("address", "too_long"),
        ("address", "not_cp932"),
    }


def test_valid_address_has_no_errors() -> None:
    address = Address(
        name="山田太郎", postal_code="001-0001", address1="北海道札幌市", phone="+81-90-1234-5678"
    )
    assert validate_address("1", address, Carrier.YAMATO, CarrierFieldLimits()) == ()


def test_blank_phone_is_optional_but_invalid_entered_phone_is_rejected() -> None:
    blank_phone = Address(
        name="山田太郎", postal_code="001-0001", address1="北海道札幌市", phone=""
    )
    invalid_phone = blank_phone.model_copy(update={"phone": "12345"})

    assert validate_address("1", blank_phone, Carrier.YAMATO, CarrierFieldLimits()) == ()
    issues = validate_address("2", invalid_phone, Carrier.YAMATO, CarrierFieldLimits())
    assert {(issue.field, issue.code) for issue in issues} == {("phone", "invalid_format")}


def sales_order() -> ShippingOrder:
    shipping = Address(
        name="発送 太郎",
        postal_code="0010001",
        address1="北海道札幌市",
        address2="中央区1",
        phone="09012345678",
    )
    return ShippingOrder(
        order_id="order-1",
        order_number="#1",
        line_items=(
            LineItem(
                sku="SKU-1",
                name="商品",
                quantity=1,
                carrier=Carrier.YAMATO,
                unit_price=Money(amount=Decimal("1000"), currency="JPY"),
            ),
        ),
        shipping_address=shipping,
        billing_address=shipping.model_copy(update={"name": "購入 花子"}),
        total=Money(amount=Decimal("1000"), currency="JPY"),
        shipping_date=date(2026, 8, 4),
        created_at=datetime.fromisoformat("2026-08-02T10:20:30+00:00"),
        payment_gateway_names=("Shopify Payments",),
        email="buyer@example.com",
    )


@pytest.mark.parametrize(
    ("field", "broken"),
    [
        ("order_number", lambda order: order.model_copy(update={"order_number": "#1😀"})),
        (
            "sku",
            lambda order: order.model_copy(
                update={"line_items": (order.line_items[0].model_copy(update={"sku": "SKU😀"}),)}
            ),
        ),
        (
            "item_name",
            lambda order: order.model_copy(
                update={"line_items": (order.line_items[0].model_copy(update={"name": "商品😀"}),)}
            ),
        ),
        ("email", lambda order: order.model_copy(update={"email": "buyer😀@example.com"})),
        (
            "payment_gateway_names",
            lambda order: order.model_copy(update={"payment_gateway_names": ("決済😀",)}),
        ),
        (
            "billing_address",
            lambda order: order.model_copy(
                update={
                    "billing_address": order.billing_address.model_copy(
                        update={"address2": "中央区😀"}
                    )
                }
            ),
        ),
        (
            "shipping_address",
            lambda order: order.model_copy(
                update={
                    "shipping_address": order.shipping_address.model_copy(update={"phone": "090😀"})
                }
            ),
        ),
    ],
)
def test_sales_validation_rejects_cp932_in_every_dynamic_string_group(
    field: str,
    broken: object,
) -> None:
    order = broken(sales_order())  # type: ignore[operator]

    issues = validate_sales_order(order)

    assert any(issue.field == field and issue.code == "not_cp932" for issue in issues)
    assert all(issue.reason == "CP932で表現できない文字が含まれています" for issue in issues)
