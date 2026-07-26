from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path
from typing import Any

MAX_PREVIEW_LIMIT = 1000
DEFAULT_PREVIEW_LIMIT = 200
MAX_TEXT_PREVIEW_CHARS = 200_000

TABLE_EXTS = {".csv", ".xls", ".xlsx"}
TEXT_EXTS = {".json", ".log", ".md", ".markdown", ".txt"}
INLINE_EXTS = {".gif", ".jpeg", ".jpg", ".pdf", ".png", ".webp"}


class FilePreviewError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def build_file_preview(
    path: Path,
    *,
    display_path: str = "",
    inline_url: str = "",
    limit: int = DEFAULT_PREVIEW_LIMIT,
    name: str = "",
    offset: int = 0,
    sheet: str | None = None,
) -> dict[str, Any]:
    target = path.resolve()
    if not target.is_file():
        raise FilePreviewError("file_not_found", "file not found")

    ext = target.suffix.lower()
    safe_offset = max(0, int(offset or 0))
    safe_limit = max(1, min(int(limit or DEFAULT_PREVIEW_LIMIT), MAX_PREVIEW_LIMIT))
    common = {
        "display_path": display_path,
        "ext": ext,
        "mime_type": _guess_preview_mime(ext),
        "name": name or target.name,
        "size": target.stat().st_size,
    }

    if ext == ".csv":
        return common | _csv_preview(target, offset=safe_offset, limit=safe_limit)
    if ext == ".xlsx":
        return common | _xlsx_preview(target, sheet=sheet, offset=safe_offset, limit=safe_limit)
    if ext == ".xls":
        return common | _xls_preview(target, sheet=sheet, offset=safe_offset, limit=safe_limit)
    if ext in TEXT_EXTS:
        return common | _text_preview(target)
    if ext in INLINE_EXTS and inline_url:
        return common | {
            "inline_url": inline_url,
            "kind": "inline",
            "previewable": True,
        }
    return common | {
        "downloadable": True,
        "kind": "unsupported",
        "previewable": False,
        "reason": "preview_not_supported",
    }


def _csv_preview(path: Path, *, offset: int, limit: int) -> dict[str, Any]:
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            rows: list[list[Any]] = []
            total_rows = 0
            max_columns = 0
            with path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.reader(handle)
                for index, row in enumerate(reader):
                    total_rows = index + 1
                    if offset <= index < offset + limit:
                        clean = [_cell_value(value) for value in row]
                        rows.append(clean)
                        max_columns = max(max_columns, len(clean))
                    if index >= offset + limit and len(rows) >= limit:
                        # Continue counting is useful but can be expensive on very large CSVs.
                        # Mark the result truncated once we know more rows exist.
                        total_rows = index + 1
                        break
            return _table_payload(
                active_sheet=None,
                columns=_columns(max_columns),
                offset=offset,
                limit=limit,
                rows=rows,
                sheets=[],
                total_rows=total_rows,
                truncated=total_rows > offset + len(rows),
            ) | {"encoding": encoding}
        except UnicodeDecodeError as exc:
            last_error = exc
            continue
        except csv.Error as exc:
            last_error = exc
            continue
    raise FilePreviewError("csv_decode_failed", str(last_error or "csv decode failed"))


def _xlsx_preview(path: Path, *, sheet: str | None, offset: int, limit: int) -> dict[str, Any]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = workbook.sheetnames
        if not sheets:
            raise FilePreviewError("empty_workbook", "workbook has no sheets")
        active = sheet if sheet in sheets else sheets[0]
        worksheet = workbook[active]
        rows: list[list[Any]] = []
        max_columns = int(worksheet.max_column or 0)
        for index, row in enumerate(worksheet.iter_rows(values_only=True)):
            if index < offset:
                continue
            if index >= offset + limit:
                break
            clean = [_cell_value(value) for value in row]
            rows.append(clean)
            max_columns = max(max_columns, len(clean))
        total_rows = int(worksheet.max_row or offset + len(rows))
        return _table_payload(
            active_sheet=active,
            columns=_columns(max_columns),
            offset=offset,
            limit=limit,
            rows=rows,
            sheets=sheets,
            total_rows=total_rows,
            truncated=total_rows > offset + len(rows),
        )
    finally:
        workbook.close()


def _xls_preview(path: Path, *, sheet: str | None, offset: int, limit: int) -> dict[str, Any]:
    import xlrd

    book = xlrd.open_workbook(path, on_demand=True)
    try:
        sheets = book.sheet_names()
        if not sheets:
            raise FilePreviewError("empty_workbook", "workbook has no sheets")
        active = sheet if sheet in sheets else sheets[0]
        worksheet = book.sheet_by_name(active)
        end = min(worksheet.nrows, offset + limit)
        rows = [
            [_cell_value(value) for value in worksheet.row_values(index)]
            for index in range(offset, end)
        ]
        max_columns = max([worksheet.ncols, *[len(row) for row in rows]], default=0)
        return _table_payload(
            active_sheet=active,
            columns=_columns(max_columns),
            offset=offset,
            limit=limit,
            rows=rows,
            sheets=sheets,
            total_rows=worksheet.nrows,
            truncated=worksheet.nrows > offset + len(rows),
        )
    finally:
        book.release_resources()


def _text_preview(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    truncated = len(data) > MAX_TEXT_PREVIEW_CHARS
    sample = data[:MAX_TEXT_PREVIEW_CHARS]
    encoding = "utf-8"
    try:
        content = sample.decode("utf-8")
    except UnicodeDecodeError:
        encoding = "gb18030"
        content = sample.decode("gb18030", errors="replace")
    return {
        "content": content,
        "encoding": encoding,
        "kind": "text",
        "previewable": True,
        "truncated": truncated,
    }


def _table_payload(
    *,
    active_sheet: str | None,
    columns: list[str],
    limit: int,
    offset: int,
    rows: list[list[Any]],
    sheets: list[str],
    total_rows: int,
    truncated: bool,
) -> dict[str, Any]:
    return {
        "active_sheet": active_sheet,
        "columns": columns,
        "kind": "table",
        "limit": limit,
        "offset": offset,
        "previewable": True,
        "rows": rows,
        "sheets": sheets,
        "total_rows": total_rows,
        "truncated": truncated,
    }


def _columns(count: int) -> list[str]:
    if count <= 0:
        return []
    return [_excel_column(index) for index in range(1, count + 1)]


def _excel_column(index: int) -> str:
    out = ""
    value = index
    while value:
        value, remainder = divmod(value - 1, 26)
        out = chr(65 + remainder) + out
    return out


def _cell_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def _guess_preview_mime(ext: str) -> str:
    if ext == ".csv":
        return "text/csv"
    if ext == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if ext == ".xls":
        return "application/vnd.ms-excel"
    if ext == ".pdf":
        return "application/pdf"
    if ext in {".md", ".markdown", ".txt", ".log"}:
        return "text/plain"
    if ext == ".json":
        return "application/json"
    if ext in {".jpeg", ".jpg", ".png", ".gif", ".webp"}:
        return f"image/{'jpeg' if ext in {'.jpg', '.jpeg'} else ext[1:]}"
    return "application/octet-stream"
