"""Modular Smart Import Engine package (backward-compatible re-exports)."""
from apps.imports.services.committers import commit_import_batch
from apps.imports.services.jobs import (
    enqueue_import_commit_job,
    process_import_job,
    process_next_import_job,
)
from apps.imports.services.mapping import (
    COLUMN_SYNONYMS,
    KNOWN_NON_QUESTION_TARGETS,
    SchoolLookup,
    resolve_school_by_name,
    suggest_column_mapping,
)
from apps.imports.services.parsers import (
    ALLOWED_EXTENSIONS,
    MAX_COLS,
    MAX_IMPORT_BYTES,
    MAX_ROWS,
    MAX_UNCOMPRESSED_XLSX_BYTES,
    MAX_WORKSHEETS,
    NON_RAW_SHEET_KEYWORDS,
    inspect_workbook_sheets,
    parse_tabular_file,
    sanitize_csv_cell,
    validate_upload_file,
)
from apps.imports.services.rollback import cancel_import_batch, rollback_import_batch
from apps.imports.services.staging import (
    _looks_like_data_row_not_header,
    _parse_consent_from_row,
    _populate_batch_rows,
    _sanitize_raw_row_for_staging,
    build_error_rows_csv,
    resolve_review_row,
    stage_import_batch,
    update_batch_mapping,
)

__all__ = [
    "ALLOWED_EXTENSIONS",
    "COLUMN_SYNONYMS",
    "KNOWN_NON_QUESTION_TARGETS",
    "MAX_COLS",
    "MAX_IMPORT_BYTES",
    "MAX_ROWS",
    "MAX_UNCOMPRESSED_XLSX_BYTES",
    "MAX_WORKSHEETS",
    "NON_RAW_SHEET_KEYWORDS",
    "SchoolLookup",
    "_looks_like_data_row_not_header",
    "_parse_consent_from_row",
    "_populate_batch_rows",
    "_sanitize_raw_row_for_staging",
    "build_error_rows_csv",
    "cancel_import_batch",
    "commit_import_batch",
    "enqueue_import_commit_job",
    "inspect_workbook_sheets",
    "parse_tabular_file",
    "process_import_job",
    "process_next_import_job",
    "resolve_review_row",
    "resolve_school_by_name",
    "rollback_import_batch",
    "sanitize_csv_cell",
    "stage_import_batch",
    "suggest_column_mapping",
    "update_batch_mapping",
    "validate_upload_file",
]
