import csv
import io
from datetime import date, datetime
from decimal import Decimal

import pytest

from wakou_transfer.domain import Address, Carrier, LineItem, Money, ShippingOrder
from wakou_transfer.sales_export import SALES_HEADERS, SalesExportError, export_sales_csv

EXPECTED_HEADERS = (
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


def make_order(*, sku: str = "SKU-1", carrier: Carrier = Carrier.SAGAWA) -> ShippingOrder:
    return ShippingOrder(
        order_id="gid://shopify/Order/1",
        order_number="#0000123",
        line_items=(
            LineItem(
                sku=sku,
                name="ぬいぐるみ",
                quantity=2,
                carrier=carrier,
                unit_price=Money(amount=Decimal("1000"), currency="JPY"),
            ),
            LineItem(
                sku="SKU-2",
                name="小物",
                quantity=1,
                carrier=Carrier.YAMATO,
                unit_price=Money(amount=Decimal("500.50"), currency="JPY"),
            ),
        ),
        shipping_address=Address(
            name="発送 太郎",
            postal_code="717-0604",
            address1="岡山県真庭市",
            address2="蒜山1",
            phone="",
        ),
        billing_address=Address(
            name="購入 花子",
            postal_code="001-0001",
            address1="北海道札幌市",
            address2="中央区1",
            phone="090-0000-0000",
        ),
        total=Money(amount=Decimal("2500.50"), currency="JPY"),
        shipping_date=date(2026, 8, 4),
        created_at=datetime.fromisoformat("2026-08-02T03:46:00+00:00"),
        payment_gateway_names=("Shopify Payments",),
        email="buyer@example.com",
    )


def rows(payload: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(payload.decode("cp932"), newline="")))


def test_headers_exactly_match_read_only_sample() -> None:
    assert SALES_HEADERS == EXPECTED_HEADERS
    assert len(SALES_HEADERS) == 90


def test_exports_one_90_column_row_per_line_item_without_trailing_blank_row() -> None:
    payload = export_sales_csv([make_order()])
    result = rows(payload)

    assert len(result) == 3
    assert all(len(row) == 90 for row in result)
    first = dict(zip(result[0], result[1], strict=True))
    second = dict(zip(result[0], result[2], strict=True))
    assert first["伝票番号"] == "0000123"
    assert first["受注日"] == "2026/8/2 12:46"
    assert first["発送方法"] == "佐川急便(e飛伝3)"
    assert second["発送方法"] == "ヤマト運輸(B2クラウド)"
    assert first["支払方法"] == "Shopify Payments"
    assert first["合計金額"] == "2500.5"
    assert first["購入者名"] == "購入 花子"
    assert first["購入者カナ"] == ""
    assert first["購入者郵便番号"] == "0010001"
    assert first["購入者住所1"] == "北海道札幌市"
    assert first["購入者住所2"] == "中央区1"
    assert first["購入者電話番号"] == "09000000000"
    assert first["購入者メールアドレス"] == "buyer@example.com"
    assert first["発送先名"] == "発送 太郎"
    assert first["発送先カナ"] == ""
    assert first["発送先電話番号"] == ""
    assert first["商品コード"] == "SKU-1"
    assert first["商品名"] == "ぬいぐるみ"
    assert first["受注数"] == "2"
    assert first["商品単価"] == "1000"
    assert first["小計"] == "2000"
    assert first["キャンセル"] == "0"
    assert first["引当数"] == "2"
    assert all(first[name] == "0" for name in EXPECTED_HEADERS[64:])
    assert payload.endswith(b"\r\n")
    assert not payload.endswith(b"\r\n\r\n")


def test_exports_blank_sku_as_empty_product_code_without_generating_a_substitute() -> None:
    result = rows(export_sales_csv([make_order(sku="")]))

    assert all(len(row) == 90 for row in result)
    first = dict(zip(result[0], result[1], strict=True))
    second = dict(zip(result[0], result[2], strict=True))
    assert first["商品コード"] == ""
    assert second["商品コード"] == "SKU-2"


def test_uses_shipping_address_when_billing_address_is_absent() -> None:
    order = make_order().model_copy(update={"billing_address": None})
    result = rows(export_sales_csv([order]))
    row = dict(zip(result[0], result[1], strict=True))
    assert row["購入者名"] == "発送 太郎"


@pytest.mark.parametrize(
    ("order", "message"),
    [
        (make_order(carrier=Carrier.NEEDS_REVIEW), "発送方法"),
    ],
)
def test_rejects_rows_missing_required_sales_values(order: ShippingOrder, message: str) -> None:
    with pytest.raises(SalesExportError, match=message):
        export_sales_csv([order])


def test_wraps_cp932_encoding_failure_as_sales_export_error() -> None:
    item = make_order().line_items[0].model_copy(update={"name": "ぬいぐるみ😀"})
    order = make_order().model_copy(update={"line_items": (item,)})

    with pytest.raises(SalesExportError, match="CP932で表現できない文字"):
        export_sales_csv([order])
