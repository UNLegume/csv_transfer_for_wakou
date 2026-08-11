import csv
import io
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote

import pytest

from wakou_transfer.app import create_app
from wakou_transfer.config import AppConfig
from wakou_transfer.domain import Address, Carrier, LineItem, Money, ShippingOrder
from wakou_transfer.history import ExportHistory

from .test_app import FakeShopifyClient, client_for


def config() -> AppConfig:
    return AppConfig.model_validate({"auth_username": "operator", "auth_password": "test-secret"})


def make_order(number: int, carrier: Carrier | None, *, sku: str = "SKU") -> ShippingOrder:
    address = Address(
        name="山田 太郎",
        postal_code="0010001",
        address1="北海道札幌市中央区1-1",
        phone="09012345678",
    )
    return ShippingOrder(
        order_id=f"order-{number}",
        order_number=f"#{number}",
        line_items=(
            LineItem(
                sku=f"{sku}{number}" if sku else "",
                name="商品",
                quantity=1,
                carrier=carrier,
                unit_price=Money(amount=Decimal("1000"), currency="JPY"),
            ),
        ),
        shipping_address=address,
        billing_address=address,
        total=Money(amount=Decimal("1000"), currency="JPY"),
        shipping_date=date(2026, 8, 4),
        created_at=datetime.fromisoformat("2026-08-02T10:20:30+00:00"),
        payment_gateway_names=("Shopify Payments",),
        email="buyer@example.com",
    )


def zip_members(payload: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.mark.asyncio
async def test_bundle_uses_one_order_set_for_sales_and_nonempty_carriers(
    tmp_path: Path,
) -> None:
    orders = (make_order(1, Carrier.YAMATO), make_order(2, Carrier.SAGAWA))
    history = ExportHistory(tmp_path / "history.sqlite3")
    async with client_for(create_app(config(), FakeShopifyClient(orders), history)) as client:
        preview = (
            await client.post(
                "/api/preview",
                json={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-02",
                    "shipping_date": "2026-08-04",
                },
            )
        ).json()
        response = await client.post(
            "/api/export/bundle",
            json={
                "preview_id": preview["preview_id"],
                "order_ids": ["order-1", "order-2"],
                "overrides": {},
            },
        )

    assert response.status_code == 200
    assert "ワコウ出荷データ_" in unquote(response.headers["content-disposition"])
    members = zip_members(response.content)
    assert len(members) == 3
    sales_name = next(name for name in members if name.startswith("販売データ_"))
    rows = list(csv.reader(io.StringIO(members[sales_name].decode("cp932"))))
    assert {row[1] for row in rows[1:]} == {"1", "2"}
    assert history.exported_order_ids(["order-1", "order-2"]) == {"order-1", "order-2"}


@pytest.mark.asyncio
async def test_bundle_omits_empty_carrier_and_applies_manual_carrier_to_sales(
    tmp_path: Path,
) -> None:
    orders = (make_order(1, None),)
    async with client_for(
        create_app(config(), FakeShopifyClient(orders), ExportHistory(tmp_path / "history.sqlite3"))
    ) as client:
        preview = (
            await client.post(
                "/api/preview",
                json={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-02",
                    "shipping_date": "2026-08-04",
                },
            )
        ).json()
        response = await client.post(
            "/api/export/bundle",
            json={
                "preview_id": preview["preview_id"],
                "order_ids": ["order-1"],
                "overrides": {"order-1": "sagawa"},
            },
        )

    assert response.status_code == 200
    members = zip_members(response.content)
    assert not any(name.startswith("ヤマト") for name in members)
    assert any(name.startswith("佐川") for name in members)
    sales = next(value for name, value in members.items() if name.startswith("販売データ_"))
    assert "佐川急便(e飛伝3)" in sales.decode("cp932")


@pytest.mark.asyncio
async def test_preview_and_bundle_export_blank_sku_as_empty_sales_product_code(
    tmp_path: Path,
) -> None:
    orders = (make_order(1, Carrier.YAMATO, sku=""),)
    async with client_for(
        create_app(config(), FakeShopifyClient(orders), ExportHistory(tmp_path / "history.sqlite3"))
    ) as client:
        preview = (
            await client.post(
                "/api/preview",
                json={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-02",
                    "shipping_date": "2026-08-04",
                },
            )
        ).json()
        response = await client.post(
            "/api/export/bundle",
            json={"preview_id": preview["preview_id"], "order_ids": ["order-1"]},
        )

    assert preview["orders"][0]["errors"] == []
    assert response.status_code == 200
    members = zip_members(response.content)
    sales = next(value for name, value in members.items() if name.startswith("販売データ_"))
    rows = list(csv.reader(io.StringIO(sales.decode("cp932"))))
    assert all(len(row) == 90 for row in rows)
    product_code_index = rows[0].index("商品コード")
    assert rows[1][product_code_index] == ""


@pytest.mark.asyncio
async def test_bundle_reexport_records_reason_for_each_selected_order(tmp_path: Path) -> None:
    orders = (make_order(1, Carrier.YAMATO), make_order(2, Carrier.SAGAWA))
    history = ExportHistory(tmp_path / "history.sqlite3")
    history.record_batch(
        "old", [("order-1", "#1", Carrier.YAMATO), ("order-2", "#2", Carrier.SAGAWA)]
    )
    async with client_for(create_app(config(), FakeShopifyClient(orders), history)) as client:
        preview = (
            await client.post(
                "/api/preview",
                json={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-02",
                    "shipping_date": "2026-08-04",
                },
            )
        ).json()
        blocked = await client.post(
            "/api/export/bundle",
            json={"preview_id": preview["preview_id"], "order_ids": ["order-1", "order-2"]},
        )
        allowed = await client.post(
            "/api/export/bundle",
            json={
                "preview_id": preview["preview_id"],
                "order_ids": ["order-1", "order-2"],
                "reexport_reason": "ブラウザ保存失敗",
            },
        )

    assert blocked.status_code == 409
    assert allowed.status_code == 200
    recent = history.list_recent(limit=2)
    assert {record.reexport_reason for record in recent} == {"ブラウザ保存失敗"}


@pytest.mark.asyncio
async def test_bundle_reexport_rejects_reason_outside_fixed_allowlist(tmp_path: Path) -> None:
    orders = (make_order(1, Carrier.YAMATO),)
    history = ExportHistory(tmp_path / "history.sqlite3")
    history.record("old", "order-1", "#1", Carrier.YAMATO)
    async with client_for(create_app(config(), FakeShopifyClient(orders), history)) as client:
        preview = (
            await client.post(
                "/api/preview",
                json={
                    "start_date": "2026-08-01",
                    "end_date": "2026-08-02",
                    "shipping_date": "2026-08-04",
                },
            )
        ).json()
        response = await client.post(
            "/api/export/bundle",
            json={
                "preview_id": preview["preview_id"],
                "order_ids": ["order-1"],
                "reexport_reason": "顧客 山田太郎 090-1234-5678",
            },
        )

    assert response.status_code == 422
    assert len(history.list_recent()) == 1
