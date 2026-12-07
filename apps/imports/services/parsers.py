"""Tabular file validation, ZIP-bomb protection, worksheet inspection, and CSV/XLSX streaming parsers."""
import csv
import datetime
import io
import os
import tempfile
import zipfile

import openpyxl
from django.core.exceptions import ValidationError

MAX_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB compressed
MAX_UNCOMPRESSED_XLSX_BYTES = 50 * 1024 * 1024  # 50 MB ZIP bomb guard
MAX_WORKSHEETS = 20
MAX_ROWS = 50000
MAX_COLS = 150
ALLOWED_EXTENSIONS = (".xlsx", ".csv")
NON_RAW_SHEET_KEYWORDS = ("dashboard", "rekap", "cek capaian", "wajib baca", "log delete")


def sanitize_csv_cell(value) -> str:
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s


def validate_upload_file(file_bytes: bytes, file_name: str) -> None:
    lower = (file_name or "").lower()
    if not lower.endswith(ALLOWED_EXTENSIONS):
        raise ValidationError("Format berkas harus .xlsx atau .csv.")
    if not file_bytes:
        raise ValidationError("Berkas kosong.")
    if len(file_bytes) > MAX_IMPORT_BYTES:
        raise ValidationError("Ukuran berkas melebihi batas maksimal 10 MB.")
    if lower.endswith(".xlsx"):
        if not file_bytes.startswith(b"PK"):
            raise ValidationError("Berkas .xlsx tidak valid atau rusak (header ZIP tidak ditemukan).")
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes), "r") as zf:
                infos = zf.infolist()
                total_uncompressed = sum(info.file_size for info in infos)
                if total_uncompressed > MAX_UNCOMPRESSED_XLSX_BYTES:
                    raise ValidationError(
                        "Berkas .xlsx ditolak: ukuran ekstrak melebihi batas keamanan 50 MB (proteksi ZIP bomb)."
                    )
        except zipfile.BadZipFile as exc:
            raise ValidationError("Berkas .xlsx rusak atau tidak dapat dibaca sebagai arsip ZIP.") from exc


def inspect_workbook_sheets(file_bytes: bytes, file_name: str) -> list[dict]:
    validate_upload_file(file_bytes, file_name)
    if file_name.lower().endswith(".csv"):
        return [{"name": "CSV", "is_likely_raw": True, "note": "Berkas CSV"}]

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    wb = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
        wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
        if len(wb.sheetnames) > MAX_WORKSHEETS:
            raise ValidationError(f"Jumlah worksheet ({len(wb.sheetnames)}) melebihi batas maksimal {MAX_WORKSHEETS}.")
        sheets = []
        for name in wb.sheetnames:
            low = name.lower()
            is_non_raw = any(kw in low for kw in NON_RAW_SHEET_KEYWORDS)
            sheets.append(
                {
                    "name": name,
                    "is_likely_raw": not is_non_raw,
                    "note": "Sheet ringkasan/rekap (disarankan abaikan)" if is_non_raw else "Kandidat data mentah",
                }
            )
        return sheets
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Gagal membaca workbook Excel: {exc}") from exc
    finally:
        if wb is not None:
            wb.close()
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _decode_csv_text(file_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValidationError("Encoding CSV tidak didukung; gunakan UTF-8.")


def _consume_row_stream(row_iter, *, has_header: bool, header_row: int):
    headers = []
    parsed = []
    total_seen = 0

    for idx, raw_row in enumerate(row_iter, start=1):
        total_seen = idx
        if idx > MAX_ROWS:
            raise ValidationError(f"Jumlah baris melebihi batas maksimal {MAX_ROWS}.")
        row_list = list(raw_row)
        if len(row_list) > MAX_COLS:
            raise ValidationError(f"Jumlah kolom ({len(row_list)}) melebihi batas maksimal {MAX_COLS}.")

        if has_header:
            if idx < header_row:
                continue
            if idx == header_row:
                headers = [
                    str(cell).strip()
                    if cell is not None and str(cell).strip()
                    else openpyxl.utils.get_column_letter(c + 1)
                    for c, cell in enumerate(row_list)
                ]
                continue
        else:
            if idx == 1:
                headers = [openpyxl.utils.get_column_letter(c + 1) for c in range(len(row_list))]

        if len(row_list) > len(headers):
            for c in range(len(headers), len(row_list)):
                headers.append(openpyxl.utils.get_column_letter(c + 1))

        if all(cell is None or str(cell).strip() == "" for cell in row_list):
            continue

        row_dict = {}
        for c, col_name in enumerate(headers):
            val = row_list[c] if c < len(row_list) else None
            if isinstance(val, (datetime.datetime, datetime.date)):
                val = val.strftime("%d/%m/%Y")
            row_dict[col_name] = "" if val is None else str(val).strip()
        parsed.append((idx, row_dict))

    if total_seen == 0:
        raise ValidationError("Worksheet yang dipilih kosong.")
    if has_header and header_row > total_seen:
        raise ValidationError(f"Baris header {header_row} melebihi jumlah baris berkas ({total_seen}).")
    if not headers:
        raise ValidationError("Header kolom tidak ditemukan.")
    return headers, parsed


def parse_tabular_file(
    file_bytes: bytes,
    file_name: str,
    *,
    sheet_name: str = "",
    has_header: bool = True,
    header_row: int = 1,
):
    """Streaming-friendly parser enforcing sheet, header, row, and column limits."""
    validate_upload_file(file_bytes, file_name)
    if has_header and header_row < 1:
        raise ValidationError("Nomor baris header tidak valid (minimal 1).")

    lower = file_name.lower()
    if lower.endswith(".csv"):
        text = _decode_csv_text(file_bytes)
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        row_iter = csv.reader(io.StringIO(text), dialect=dialect)
        sheets = ["CSV"]
        chosen_sheet = "CSV"
        headers, parsed = _consume_row_stream(row_iter, has_header=has_header, header_row=header_row)
        return headers, parsed, sheets, chosen_sheet

    fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
    wb = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
        wb = openpyxl.load_workbook(tmp_path, read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        if len(sheets) > MAX_WORKSHEETS:
            raise ValidationError(f"Jumlah worksheet melebihi batas maksimal {MAX_WORKSHEETS}.")
        if sheet_name:
            if sheet_name not in sheets:
                raise ValidationError(f"Worksheet '{sheet_name}' tidak ditemukan di workbook.")
            chosen_sheet = sheet_name
        else:
            chosen_sheet = sheets[0]
        ws = wb[chosen_sheet]
        row_iter = ws.iter_rows(values_only=True)
        headers, parsed = _consume_row_stream(row_iter, has_header=has_header, header_row=header_row)
        return headers, parsed, sheets, chosen_sheet
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Berkas Excel tidak dapat diproses: {exc}") from exc
    finally:
        if wb is not None:
            wb.close()
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
