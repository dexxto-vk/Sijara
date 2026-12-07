# Generated for SIJARA Phase 3: DB-backed ImportJob queue and PROCESSING batch status.

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("imports", "0005_importbatch_duplicate_of_batch_code_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="importbatch",
            name="status",
            field=models.CharField(
                choices=[
                    ("UPLOADED", "Diunggah"),
                    ("MAPPED", "Dipetakan"),
                    ("VALIDATED", "Tervalidasi"),
                    ("NEEDS_REVIEW", "Perlu Rekonsiliasi"),
                    ("PROCESSING", "Sedang Diproses"),
                    ("COMMITTED", "Tersimpan"),
                    ("ROLLED_BACK", "Di-rollback"),
                    ("CANCELLED", "Dibatalkan"),
                    ("FAILED", "Gagal"),
                ],
                db_index=True,
                default="UPLOADED",
                max_length=20,
            ),
        ),
        migrations.CreateModel(
            name="ImportJob",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("job_type", models.CharField(choices=[("COMMIT", "Simpan Batch")], default="COMMIT", max_length=20)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("QUEUED", "Menunggu Antrean"),
                            ("RUNNING", "Sedang Diproses"),
                            ("COMPLETED", "Selesai"),
                            ("FAILED", "Gagal"),
                        ],
                        db_index=True,
                        default="QUEUED",
                        max_length=20,
                    ),
                ),
                ("override_duplicate", models.BooleanField(default=False)),
                ("override_reason", models.TextField(blank=True, default="")),
                ("total_rows", models.PositiveIntegerField(default=0)),
                ("processed_rows", models.PositiveIntegerField(default=0)),
                ("created_count", models.PositiveIntegerField(default=0)),
                ("error_message", models.TextField(blank=True, default="")),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "batch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="jobs",
                        to="imports.importbatch",
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="requested_import_jobs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Antrean Proses Import",
                "verbose_name_plural": "Antrean Proses Import",
                "ordering": ["-created_at"],
            },
        ),
    ]
