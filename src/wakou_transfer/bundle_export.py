"""生成済みCSVをWindows互換のZIPファイルへまとめる。"""

import io
import zipfile
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9), name="JST")


def _required_payload(value: object, field: str) -> bytes:
    if not isinstance(value, bytes):
        raise TypeError(f"{field} must be bytes")
    if not value:
        raise ValueError(f"{field} must not be empty")
    return value


def _optional_payload(value: object, field: str) -> bytes | None:
    if value is None:
        return None
    return _required_payload(value, field)


def _japanese_time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(JST)
    if not isinstance(value, datetime):
        raise TypeError("generated_at must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("generated_at must include timezone information")

    local = value.astimezone(JST)
    if not 1980 <= local.year <= 2107:
        raise ValueError("generated_at is outside the ZIP timestamp range")
    return local


def _write_member(
    archive: zipfile.ZipFile,
    filename: str,
    payload: bytes,
    generated_at: datetime,
) -> None:
    member = zipfile.ZipInfo(
        filename=filename,
        date_time=(
            generated_at.year,
            generated_at.month,
            generated_at.day,
            generated_at.hour,
            generated_at.minute,
            generated_at.second,
        ),
    )
    member.compress_type = zipfile.ZIP_DEFLATED
    member.create_system = 0  # 展開先でUnix権限ではなくWindows/DOS属性として扱わせる。
    archive.writestr(member, payload)


def export_bundle(
    yamato_csv: bytes | None,
    sagawa_csv: bytes | None,
    sales_csv: bytes,
    generated_at: datetime | None = None,
) -> tuple[bytes, str]:
    """生成済みCSVをZIP化し、ZIP bytesとWindows互換ファイル名を返す。

    ``None`` の配送会社CSVは格納せず、販売データCSVは常に格納する。
    ``generated_at`` は日本時間へ変換され、ファイル名とZIP member日時に使われる。
    """
    yamato = _optional_payload(yamato_csv, "yamato_csv")
    sagawa = _optional_payload(sagawa_csv, "sagawa_csv")
    sales = _required_payload(sales_csv, "sales_csv")
    local_time = _japanese_time(generated_at)
    stamp = local_time.strftime("%Y%m%d%H%M")

    members = (
        (f"ヤマト送り状_{stamp}.csv", yamato),
        (f"佐川送り状_{stamp}.csv", sagawa),
        (f"販売データ_{stamp}.csv", sales),
    )
    output = io.BytesIO()
    with zipfile.ZipFile(output, mode="w") as archive:
        for filename, payload in members:
            if payload is not None:
                _write_member(archive, filename, payload, local_time)

    return output.getvalue(), f"ワコウ出荷データ_{stamp}.zip"
