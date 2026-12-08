"""Read-only governance report identifying historical screenings needing consent or clinical age review.

Never auto-deletes historical data; outputs a structured report for controlled governance remediation.
"""
import json

from django.core.management.base import BaseCommand

from apps.participants.models import ScreeningRecord
from apps.participants.normalizers import evaluate_clinical_age_eligibility
from apps.screening.models import Instrument, ScreeningResult


class Command(BaseCommand):
    help = (
        "Laporan identifikasi read-only untuk catatan skrining historis dengan status persetujuan "
        "UNKNOWN/PENDING, DECLINED yang masih memuat jawaban, atau usia di luar rentang instrumen."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Keluarkan laporan dalam format JSON.",
        )

    def handle(self, *args, **options):
        instruments = {i.code: i for i in Instrument.objects.all()}
        scored_ids = set(ScreeningResult.objects.values_list("screening_id", flat=True))

        declined_with_answers = []
        declined_with_scores = []
        unknown_or_pending_consent = []
        unknown_with_scores = []
        missing_dob = []
        out_of_age_range = []
        invalid_or_conflicting_age = []

        for scr in ScreeningRecord.objects.select_related("participant").iterator(chunk_size=500):
            has_score = scr.id in scored_ids
            if scr.consent_status == ScreeningRecord.ConsentStatus.DECLINED:
                if scr.raw_responses:
                    declined_with_answers.append(scr.screening_code)
                if has_score:
                    declined_with_scores.append(scr.screening_code)
                continue

            if scr.consent_status != ScreeningRecord.ConsentStatus.OBTAINED:
                unknown_or_pending_consent.append(scr.screening_code)
                if has_score:
                    unknown_with_scores.append(scr.screening_code)

            inst = instruments.get(scr.instrument_code)
            age_check = evaluate_clinical_age_eligibility(
                dob=scr.participant.dob,
                screening_date=scr.screening_date,
                min_age=inst.min_age if inst else 7,
                max_age=inst.max_age if inst else 18,
                explicit_age=scr.participant.age_years,
                respondent_type=scr.respondent_type,
            )
            if not age_check["eligible"]:
                rc = age_check["reason_code"]
                if rc == "MISSING_DOB":
                    missing_dob.append(scr.screening_code)
                elif rc == "OUT_OF_AGE_RANGE":
                    out_of_age_range.append(scr.screening_code)
                else:
                    invalid_or_conflicting_age.append(scr.screening_code)

        report = {
            "mode": "read_only_audit",
            "auto_deleted_records": 0,
            "counts": {
                "declined_with_retained_answers": len(declined_with_answers),
                "declined_with_clinical_scores": len(declined_with_scores),
                "unknown_or_pending_consent": len(unknown_or_pending_consent),
                "unknown_consent_with_clinical_scores": len(unknown_with_scores),
                "missing_dob": len(missing_dob),
                "out_of_age_range": len(out_of_age_range),
                "invalid_or_conflicting_age": len(invalid_or_conflicting_age),
            },
            "sample_codes": {
                "declined_with_retained_answers": declined_with_answers[:50],
                "declined_with_clinical_scores": declined_with_scores[:50],
                "unknown_consent_with_clinical_scores": unknown_with_scores[:50],
                "out_of_age_range": out_of_age_range[:50],
                "invalid_or_conflicting_age": invalid_or_conflicting_age[:50],
            },
        }

        if options["as_json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            return

        self.stdout.write(self.style.SUCCESS("[SIJARA-CONSENT-AGE-AUDIT] Laporan Read-Only:"))
        for k, v in report["counts"].items():
            self.stdout.write(f"  - {k}: {v}")
