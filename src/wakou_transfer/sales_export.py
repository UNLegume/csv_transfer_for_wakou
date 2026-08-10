"""ワコウ指定形式の販売データCSVを生成する。"""

import csv
import io
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Final
from zoneinfo import ZoneInfo

from .domain import Address, Carrier, LineItem, ShippingOrder
from .validation import normalize_phone, normalize_postal_code

SALES_HEADERS: Final = (
    "店舗名",
    "伝票番号",
    "受注番号",
    "受注日",
    "取込日",
    "受注状態",
    "発送方法",
    "支払方法",
    "合計金額",
    "税金",
    "手数料",
    "送料",
    "その他",
    "ポイント",
    "商品計",
    "備考",
    "入金金額",
    "入金区分",
    "入金日",
    "納品書印刷指示日",
    "納品書発行日",
    "納品書備考",
    "出荷日",
    "出荷予定日",
    "作業者欄",
    "ピック指示内容",
    "ラベル発行日",
    "配送日",
    "配送時間帯",
    "配送伝票番号",
    "クレジット区分",
    "名義人",
    "有効期限",
    "承認番号",
    "承認金額",
    "承認区分",
    "承認日",
    "購入者名",
    "購入者カナ",
    "購入者郵便番号",
    "購入者住所1",
    "購入者住所2",
    "購入者電話番号",
    "購入者ＦＡＸ",
    "購入者メールアドレス",
    "発送先名",
    "発送先カナ",
    "発送先郵便番号",
    "発送先住所1",
    "発送先住所2",
    "発送先電話番号",
    "発送先ＦＡＸ",
    "配送備考",
    "商品コード",
    "商品名",
    "受注数",
    "商品単価",
    "掛率",
    "小計",
    "商品オプション",
    "キャンセル",
    "引当数",
    "引当日",
    "消費税率",
    "請求金額（0%）",
    "請求金額（8%）",
    "請求金額（10%）",
    "請求額に対する税額（8%）",
    "請求額に対する税額（10%）",
    "手数料（0%）",
    "手数料（8%）",
    "手数料（10%）",
    "他費用（0%）",
    "他費用（8%）",
    "他費用（10%）",
    "按分済みクーポン割引額（0%）",
    "按分済みクーポン割引額（8%）",
    "按分済みクーポン割引額（10%）",
    "クーポン割引額（0%）",
    "クーポン割引額（8%）",
    "クーポン割引額（10%）",
    "クーポン割引額（按分）",
    "按分済みポイント（0%）",
    "按分済みポイント（8%）",
    "按分済みポイント（10%）",
    "ポイント（0%）",
    "ポイント（8%）",
    "ポイント（10%）",
    "ポイント（按分）",
    "ポイント（支払い）",
)

_JST: Final = ZoneInfo("Asia/Tokyo")
_CARRIER_NAMES: Final = {
    Carrier.YAMATO: "ヤマト運輸(B2クラウド)",
    Carrier.SAGAWA: "佐川急便(e飛伝3)",
}


class SalesExportError(ValueError):
    """販売データに必須の値がない。"""


def _decimal(value: Decimal) -> str:
    rendered = format(value, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _date_time(value: datetime) -> str:
    local = value.astimezone(_JST) if value.tzinfo is not None else value
    return f"{local.year}/{local.month}/{local.day} {local.hour}:{local.minute:02d}"


def _address_columns(address: Address) -> list[str]:
    return [
        address.name,
        "",
        normalize_postal_code(address.postal_code),
        address.address1,
        address.address2,
        normalize_phone(address.phone),
    ]


def _row(order: ShippingOrder, item: LineItem) -> list[str]:
    if not item.sku:
        raise SalesExportError(f"注文 {order.order_number} の商品コード(SKU)が空です")
    carrier_kind = item.carrier
    carrier = _CARRIER_NAMES.get(carrier_kind) if carrier_kind is not None else None
    if carrier is None:
        raise SalesExportError(f"注文 {order.order_number} の発送方法が未確定です")
    if order.created_at is None:
        raise SalesExportError(f"注文 {order.order_number} の受注日がありません")
    if item.unit_price is None:
        raise SalesExportError(f"商品 {item.sku} の商品単価がありません")

    buyer = order.billing_address or order.shipping_address
    unit_price = item.unit_price.amount
    subtotal = unit_price * item.quantity
    values = [""] * len(SALES_HEADERS)
    populated = {
        "伝票番号": order.order_number.replace("#", ""),
        "受注日": _date_time(order.created_at),
        "発送方法": carrier,
        "支払方法": ", ".join(order.payment_gateway_names),
        "合計金額": _decimal(order.total.amount),
        "商品計": _decimal(subtotal),
        "入金金額": _decimal(order.total.amount),
        "入金区分": "入金済み",
        "購入者メールアドレス": order.email,
        "商品コード": item.sku,
        "商品名": item.name,
        "受注数": str(item.quantity),
        "商品単価": _decimal(unit_price),
        "小計": _decimal(subtotal),
        "キャンセル": "0",
        "引当数": str(item.quantity),
    }
    for name, value in populated.items():
        values[SALES_HEADERS.index(name)] = value
    buyer_values = _address_columns(buyer)
    shipping_values = _address_columns(order.shipping_address)
    values[SALES_HEADERS.index("購入者名") : SALES_HEADERS.index("購入者電話番号") + 1] = (
        buyer_values
    )
    values[SALES_HEADERS.index("発送先名") : SALES_HEADERS.index("発送先電話番号") + 1] = (
        shipping_values
    )
    for index in range(64, len(values)):
        values[index] = "0"
    return values


def export_sales_csv(orders: Iterable[ShippingOrder]) -> bytes:
    """注文の商品ごとに1行の90列販売データCSVをCP932で返す。"""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(SALES_HEADERS)
    for order in orders:
        for item in order.line_items:
            writer.writerow(_row(order, item))
    try:
        return output.getvalue().encode("cp932")
    except UnicodeEncodeError as exc:
        raise SalesExportError("販売データにCP932で表現できない文字が含まれています") from exc
