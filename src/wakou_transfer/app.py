"""送り状CSV生成用FastAPIアプリケーション。"""

from collections.abc import Callable
from datetime import date
from pathlib import Path
from secrets import compare_digest
from time import monotonic
from typing import Annotated, Protocol
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .bundle_export import export_bundle
from .config import AppConfig, CarrierFieldLimits
from .csv_export import export_sagawa_csv, export_yamato_csv
from .domain import Carrier, ShippingOrder
from .history import REEXPORT_REASONS, ExportHistory
from .routing import RoutingDecision, route_order
from .sales_export import SalesExportError, export_sales_csv
from .shopify import ShopifyClient
from .validation import Severity, ValidationIssue, validate_address, validate_sales_order


class OrderSource(Protocol):
    async def fetch_orders(
        self,
        start_date: date,
        end_date: date,
        *,
        shipping_date: date,
        financial_status: str = "paid",
        fulfillment_status: str | None = None,
        include_cancelled: bool = False,
    ) -> tuple[ShippingOrder, ...]: ...


class PreviewRequest(BaseModel):
    start_date: date
    end_date: date
    shipping_date: date


class ExportRequest(BaseModel):
    preview_id: str
    order_ids: list[str] = Field(min_length=1)
    overrides: dict[str, Carrier] = Field(default_factory=dict)
    reexport_reason: str | None = None


class PreviewStore:
    def __init__(
        self,
        *,
        max_batches: int = 20,
        ttl_seconds: float = 900,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._batches: dict[str, tuple[float, tuple[ShippingOrder, ...]]] = {}
        self._max_batches = max_batches
        self._ttl_seconds = ttl_seconds
        self._clock = clock

    def _purge_expired(self) -> None:
        now = self._clock()
        expired = [
            preview_id
            for preview_id, (created_at, _) in self._batches.items()
            if now - created_at >= self._ttl_seconds
        ]
        for preview_id in expired:
            self._batches.pop(preview_id, None)

    def put(self, orders: tuple[ShippingOrder, ...]) -> str:
        self._purge_expired()
        while len(self._batches) >= self._max_batches:
            oldest = next(iter(self._batches))
            self._batches.pop(oldest)
        preview_id = uuid4().hex
        self._batches[preview_id] = (self._clock(), orders)
        return preview_id

    def get(self, preview_id: str) -> tuple[ShippingOrder, ...] | None:
        self._purge_expired()
        batch = self._batches.get(preview_id)
        return batch[1] if batch else None

    def remove_orders(self, preview_id: str, order_ids: set[str]) -> None:
        batch = self._batches.get(preview_id)
        if batch is None:
            return
        remaining = tuple(order for order in batch[1] if order.order_id not in order_ids)
        if remaining:
            self._batches[preview_id] = (batch[0], remaining)
        else:
            self._batches.pop(preview_id, None)


def _limits(config: AppConfig, carrier: Carrier) -> CarrierFieldLimits:
    return config.limits.yamato if carrier is Carrier.YAMATO else config.limits.sagawa


def _decision(order: ShippingOrder, config: AppConfig) -> RoutingDecision:
    return route_order(order.line_items, yamato_quantity_limit=config.yamato_quantity_limit)


def _preview_order(
    order: ShippingOrder,
    config: AppConfig,
    already_exported: set[str],
) -> dict[str, object]:
    decision = _decision(order, config)
    target = decision.carrier
    issues: tuple[ValidationIssue, ...] = ()
    if target is not Carrier.NEEDS_REVIEW:
        issues = validate_address(
            order.order_number,
            order.shipping_address,
            target,
            _limits(config, target),
        )
    issues += validate_sales_order(order)
    sales_errors: list[dict[str, str]] = []
    if order.created_at is None:
        sales_errors.append(
            {"field": "created_at", "code": "required", "reason": "受注日がありません"}
        )
    for item in order.line_items:
        if not item.sku:
            sales_errors.append(
                {"field": "sku", "code": "required", "reason": "商品コード（SKU）が空です"}
            )
        if item.unit_price is None:
            sales_errors.append(
                {"field": "unit_price", "code": "required", "reason": "商品単価がありません"}
            )
    return {
        "order_id": order.order_id,
        "order_number": order.order_number,
        "recipient_name": order.shipping_address.name,
        "postal_code": order.shipping_address.postal_code,
        "address": f"{order.shipping_address.address1}{order.shipping_address.address2}",
        "phone": order.shipping_address.phone,
        "items": [
            {
                "sku": item.sku,
                "name": item.name,
                "quantity": item.quantity,
                "carrier": item.carrier.value if item.carrier else None,
            }
            for item in order.line_items
        ],
        "suggested_carrier": target.value,
        "reason": decision.explanation,
        "errors": [
            {"field": issue.field, "code": issue.code, "reason": issue.reason}
            for issue in issues
            if issue.severity is Severity.ERROR
        ]
        + sales_errors,
        "already_exported": order.order_id in already_exported,
    }


def create_app(
    config: AppConfig | None = None,
    shopify_client: OrderSource | None = None,
    history: ExportHistory | None = None,
) -> FastAPI:
    resolved_config = config or AppConfig()  # type: ignore[call-arg]
    source = shopify_client or ShopifyClient.from_env()
    export_history = history or ExportHistory(Path("data/export-history.sqlite3"))
    previews = PreviewStore()
    app = FastAPI(title="ワコウ送り状CSV変換", version="0.1.0")
    basic = HTTPBasic()

    def require_auth(
        credentials: Annotated[HTTPBasicCredentials, Depends(basic)],
    ) -> str:
        valid_user = compare_digest(credentials.username, resolved_config.auth_username)
        valid_password = compare_digest(
            credentials.password,
            resolved_config.auth_password.get_secret_value(),
        )
        if not (valid_user and valid_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="認証に失敗しました",
                headers={"WWW-Authenticate": "Basic"},
            )
        return credentials.username

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
    async def index() -> HTMLResponse:
        template = Path(__file__).with_name("templates").joinpath("index.html")
        return HTMLResponse(template.read_text(encoding="utf-8"))

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "wakou-transfer"}

    @app.get("/api/history", dependencies=[Depends(require_auth)])
    async def history_list(
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
        order_number: str | None = None,
    ) -> dict[str, object]:
        records = export_history.list_recent(
            limit=limit,
            offset=offset,
            order_number=order_number,
        )
        total = export_history.count(order_number=order_number)
        return {
            "records": [
                {
                    "batch_id": record.batch_id,
                    "order_id": record.order_id,
                    "order_number": record.order_number,
                    "carrier": record.carrier.value,
                    "exported_at": record.exported_at,
                    "reexport_reason": record.reexport_reason,
                }
                for record in records
            ],
            "total": total,
            "has_more": offset + len(records) < total,
        }

    @app.post("/api/preview", dependencies=[Depends(require_auth)])
    async def preview(request: PreviewRequest) -> dict[str, object]:
        if request.start_date > request.end_date:
            raise HTTPException(422, "開始日は終了日以前にしてください")
        try:
            orders = await source.fetch_orders(
                request.start_date,
                request.end_date,
                shipping_date=request.shipping_date,
                financial_status="paid",
                fulfillment_status="unfulfilled",
                include_cancelled=False,
            )
        except Exception as exc:
            raise HTTPException(502, "Shopifyから注文を取得できませんでした") from exc
        preview_id = previews.put(orders)
        exported = export_history.exported_order_ids([order.order_id for order in orders])
        return {
            "preview_id": preview_id,
            "orders": [_preview_order(order, resolved_config, exported) for order in orders],
        }

    @app.post("/api/export/bundle", dependencies=[Depends(require_auth)])
    async def export_zip(request: ExportRequest) -> Response:
        batch = previews.get(request.preview_id)
        if batch is None:
            raise HTTPException(404, "プレビューが見つかりません。注文を再取得してください")
        requested = set(request.order_ids)
        if len(requested) != len(request.order_ids):
            raise HTTPException(422, "同じ注文が重複して選択されています")
        selected = [order for order in batch if order.order_id in requested]
        if len(selected) != len(requested):
            raise HTTPException(422, "プレビューに存在しない注文が含まれています")

        routed: list[tuple[ShippingOrder, Carrier]] = []
        for order in selected:
            decision = _decision(order, resolved_config)
            override = request.overrides.get(order.order_id)
            if override is not None:
                try:
                    decision = decision.override(override)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            carrier = decision.carrier
            if carrier is Carrier.NEEDS_REVIEW:
                raise HTTPException(422, f"{order.order_number}: 配送会社の確認が必要です")
            issues = validate_address(
                order.order_number,
                order.shipping_address,
                carrier,
                _limits(resolved_config, carrier),
            )
            errors = [issue for issue in issues if issue.severity is Severity.ERROR]
            if errors:
                raise HTTPException(422, f"{order.order_number}: {errors[0].reason}")
            sales_issues = validate_sales_order(order)
            sales_errors = [issue for issue in sales_issues if issue.severity is Severity.ERROR]
            if sales_errors:
                raise HTTPException(422, f"{order.order_number}: {sales_errors[0].reason}")
            if any(not item.sku for item in order.line_items):
                raise HTTPException(422, f"{order.order_number}: 商品コード（SKU）が空です")
            if order.created_at is None:
                raise HTTPException(422, f"{order.order_number}: 受注日がありません")
            if any(item.unit_price is None for item in order.line_items):
                raise HTTPException(422, f"{order.order_number}: 商品単価がありません")
            assigned = order.model_copy(
                update={
                    "line_items": tuple(
                        item.model_copy(update={"carrier": carrier}) for item in order.line_items
                    )
                }
            )
            routed.append((assigned, carrier))

        already = export_history.exported_order_ids([order.order_id for order, _ in routed])
        reexport_reason = request.reexport_reason.strip() if request.reexport_reason else None
        if reexport_reason is not None and reexport_reason not in REEXPORT_REASONS:
            raise HTTPException(422, "再出力理由は指定された固定理由から選択してください")
        if already and not reexport_reason:
            raise HTTPException(409, "出力済み注文です。再出力理由を選択してください")
        if already and len(already) != len(routed):
            raise HTTPException(409, "未出力注文と再出力注文は同じZIPに混在できません")
        if reexport_reason and not already:
            raise HTTPException(422, "再出力理由は出力済み注文の再出力時だけ指定してください")

        yamato_orders = [order for order, carrier in routed if carrier is Carrier.YAMATO]
        sagawa_orders = [order for order, carrier in routed if carrier is Carrier.SAGAWA]
        try:
            sales_csv = export_sales_csv(order for order, _ in routed)
        except SalesExportError as exc:
            raise HTTPException(422, str(exc)) from exc
        body, filename = export_bundle(
            export_yamato_csv(yamato_orders, resolved_config) if yamato_orders else None,
            export_sagawa_csv(sagawa_orders, resolved_config) if sagawa_orders else None,
            sales_csv,
        )
        batch_id = uuid4().hex
        try:
            export_history.record_batch(
                batch_id,
                [(order.order_id, order.order_number, carrier) for order, carrier in routed],
                reexport_reason=reexport_reason,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not already:
            previews.remove_orders(request.preview_id, requested)
        return Response(
            body,
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
        )

    return app
