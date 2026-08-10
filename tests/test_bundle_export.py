import io
import re
import zipfile
from datetime import UTC, datetime

import pytest

from wakou_transfer.bundle_export import export_bundle

GENERATED_AT = datetime(2026, 8, 10, 3, 34, 56, tzinfo=UTC)
STAMP = "202608101234"


def open_bundle(payload: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(payload))


def test_export_bundle_contains_nonempty_carriers_and_sales_in_stable_order() -> None:
    bundle, filename = export_bundle(
        yamato_csv=b"yamato-data",
        sagawa_csv=b"sagawa-data",
        sales_csv=b"sales-data",
        generated_at=GENERATED_AT,
    )

    assert filename == f"ワコウ出荷データ_{STAMP}.zip"
    with open_bundle(bundle) as archive:
        assert archive.namelist() == [
            f"ヤマト送り状_{STAMP}.csv",
            f"佐川送り状_{STAMP}.csv",
            f"販売データ_{STAMP}.csv",
        ]
        assert [archive.read(name) for name in archive.namelist()] == [
            b"yamato-data",
            b"sagawa-data",
            b"sales-data",
        ]
        assert {item.date_time for item in archive.infolist()} == {(2026, 8, 10, 12, 34, 56)}


def test_export_bundle_omits_carriers_without_orders_but_always_keeps_sales() -> None:
    bundle, _ = export_bundle(
        yamato_csv=None,
        sagawa_csv=None,
        sales_csv=b"header\r\n",
        generated_at=GENERATED_AT,
    )

    with open_bundle(bundle) as archive:
        assert archive.namelist() == [f"販売データ_{STAMP}.csv"]


def test_export_bundle_is_reproducible_for_same_inputs_and_time() -> None:
    first = export_bundle(b"yamato", None, b"sales", GENERATED_AT)
    second = export_bundle(b"yamato", None, b"sales", GENERATED_AT)

    assert first == second


def test_generated_names_are_safe_for_windows_and_keep_japanese_readable() -> None:
    bundle, filename = export_bundle(None, b"sagawa", b"sales", GENERATED_AT)

    with open_bundle(bundle) as archive:
        names = [filename, *archive.namelist()]

    assert any("販売データ" in name for name in names)
    assert len(names) == len(set(names))
    assert all(re.search(r'[<>:"/\\|?*]', name) is None for name in names)
    assert all(not name.endswith((" ", ".")) for name in names)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("yamato_csv", b""),
        ("sagawa_csv", b""),
        ("sales_csv", b""),
        ("yamato_csv", "not-bytes"),
        ("sagawa_csv", bytearray(b"not-bytes")),
        ("sales_csv", None),
    ],
)
def test_export_bundle_rejects_empty_or_invalid_payload(field: str, value: object) -> None:
    arguments: dict[str, object] = {
        "yamato_csv": b"yamato",
        "sagawa_csv": b"sagawa",
        "sales_csv": b"sales",
        "generated_at": GENERATED_AT,
    }
    arguments[field] = value

    with pytest.raises((TypeError, ValueError), match=field):
        export_bundle(**arguments)  # type: ignore[arg-type]
