"""送り状生成前の宛先正規化・検証。"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from .config import CarrierFieldLimits
from .domain import Address, Carrier, ShippingOrder


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class ValidationIssue:
    order_number: str
    field: str
    reason: str
    code: str
    severity: Severity


_NOT_CP932_REASON = "CP932で表現できない文字が含まれています"


def _cp932_issue(order_number: str, field: str, value: str) -> ValidationIssue | None:
    try:
        value.encode("cp932")
    except UnicodeEncodeError:
        return ValidationIssue(
            order_number,
            field,
            _NOT_CP932_REASON,
            "not_cp932",
            Severity.ERROR,
        )
    return None


def normalize_postal_code(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"[-ー\s]", "", normalized)


def normalize_phone(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    compact = re.sub(r"[-ー()（）\s]", "", normalized)
    if compact.startswith("+81"):
        compact = "0" + compact[3:]
    return compact


def validate_address(
    order_number: str,
    address: Address,
    carrier: Carrier,
    limits: CarrierFieldLimits,
) -> tuple[ValidationIssue, ...]:
    del carrier  # limits are selected by the caller for the target carrier.
    issues: list[ValidationIssue] = []

    def error(field: str, code: str, reason: str) -> None:
        issues.append(ValidationIssue(order_number, field, reason, code, Severity.ERROR))

    address_text = f"{address.address1}{address.address2}"
    phone = normalize_phone(address.phone)
    required = {"name": address.name, "address": address_text, "phone": phone}
    for field, value in required.items():
        if not value:
            error(field, "required", "必須項目が未入力です")

    postal_code = normalize_postal_code(address.postal_code)
    if not re.fullmatch(r"\d{7}", postal_code):
        error("postal_code", "invalid_format", "郵便番号は7桁で入力してください")

    if phone and not re.fullmatch(r"0\d{9,10}", phone):
        error("phone", "invalid_format", "電話番号を国内形式の10桁または11桁で入力してください")

    for field, value, maximum in (
        ("name", address.name, limits.name),
        ("address", address_text, limits.address),
        ("phone", phone, limits.phone),
    ):
        if len(value) > maximum:
            error(field, "too_long", f"{maximum}文字以内で入力してください")

    for field, value in (
        ("name", address.name),
        ("address", address_text),
    ):
        issue = _cp932_issue(order_number, field, value)
        if issue is not None:
            issues.append(issue)

    return tuple(issues)


def validate_sales_order(order: ShippingOrder) -> tuple[ValidationIssue, ...]:
    """販売データCSVへ出力する可変文字列がCP932で表現可能か検証する。"""
    fields = [
        ("order_number", order.order_number.replace("#", "")),
        ("email", order.email),
        ("payment_gateway_names", ", ".join(order.payment_gateway_names)),
    ]
    fields.extend(("sku", item.sku) for item in order.line_items)
    fields.extend(("item_name", item.name) for item in order.line_items)

    # shipping の氏名・住所は送り状用 validate_address でも検証されるが、販売CSVは
    # 郵便番号・電話番号も含むため、ここでは出力される住所列を漏れなく検証する。
    for field, address in (
        ("shipping_address", order.shipping_address),
        ("billing_address", order.billing_address or order.shipping_address),
    ):
        fields.extend(
            (
                (field, address.name),
                (field, normalize_postal_code(address.postal_code)),
                (field, address.address1),
                (field, address.address2),
                (field, normalize_phone(address.phone)),
            )
        )

    return tuple(
        issue
        for field, value in fields
        if (issue := _cp932_issue(order.order_number, field, value)) is not None
    )


def has_errors(issues: tuple[ValidationIssue, ...]) -> bool:
    """CSV出力対象から除外すべきエラーがあるかを返す。"""
    return any(issue.severity is Severity.ERROR for issue in issues)
