"""Conditional PostgreSQL pg_trgm extension and trigram GIN index on normalized_name (safe no-op on SQLite)."""
from django.db import migrations


def apply_pg_trgm(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    schema_editor.execute(
        "CREATE INDEX IF NOT EXISTS idx_participant_norm_name_trgm "
        "ON participants_participant USING gin (normalized_name gin_trgm_ops);"
    )


def reverse_pg_trgm(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP INDEX IF EXISTS idx_participant_norm_name_trgm;")


class Migration(migrations.Migration):
    dependencies = [
        ("participants", "0004_remove_screeningrecord_consent_given_and_more"),
    ]

    operations = [
        migrations.RunPython(apply_pg_trgm, reverse_code=reverse_pg_trgm),
    ]
