"""Opt-in synthetic seed command for local development/testing ONLY (blocked when DEBUG=False)."""
import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.participants.models import Participant, ReportingPeriod, TargetSet
from apps.participants.services import create_participant_with_enrollment
from apps.schools.models import School, SchoolAlias, SchoolMembership, normalize_school_name


class Command(BaseCommand):
    help = "Opsional (khusus pengembangan lokal DEBUG=True): membuat data sintetis S1 sesuai P01 Section 10."

    def handle(self, *args, **options):
        if not settings.DEBUG and not options.get("force_test"):
            raise CommandError("seed_s1_demo dilarang dijalankan di lingkungan produksi (DEBUG=False).")

        schools_spec = [
            ("SD A (Fiktif)", "20102901", School.Level.SD, "Cilandak Barat", 300),
            ("SMP A (Fiktif)", "20102902", School.Level.SMP, "Cipete Selatan", 450),
            ("SMP B (Fiktif)", "20102903", School.Level.SMP, "Pondok Labu", 350),
            ("SMA A (Fiktif)", "20102904", School.Level.SMA, "Lebak Bulus", 500),
            ("SMK A (Fiktif)", "20102905", School.Level.SMK, "Gandaria Selatan", 400),
        ]
        schools = {}
        for name, npsn, lvl, kel, _ in schools_spec:
            s, _ = School.objects.get_or_create(
                name=name, defaults={"npsn": npsn, "level": lvl, "kelurahan": kel, "kecamatan": "Cilandak"}
            )
            schools[name] = s
            SchoolAlias.objects.get_or_create(
                normalized_alias=normalize_school_name(name.replace("(Fiktif)", "")),
                defaults={"school": s, "alias_name": name.replace(" (Fiktif)", "")},
            )

        def mk_user(email, name, role, status, inst, pwd, school=None):
            u, created = User.objects.get_or_create(
                email=email,
                defaults={
                    "full_name": name,
                    "role": role,
                    "approval_status": status,
                    "institution": inst,
                    "assigned_school": school,
                    "is_active": status != User.ApprovalStatus.INACTIVE,
                    "is_staff": role == User.Role.ADMIN,
                    "is_superuser": role == User.Role.ADMIN,
                    "verified_at": timezone.now() if status == User.ApprovalStatus.APPROVED else None,
                },
            )
            if created:
                u.set_password(pwd)
                u.save()
            return u

        admin = mk_user("admin@sijara.local", "Admin SIJARA (Fiktif)", User.Role.ADMIN, User.ApprovalStatus.APPROVED, "Puskesmas Kecamatan Cilandak", "AdminSijara2026!")
        mk_user("pj.keswa@sijara.local", "dr. Nadia PJ Keswa (Fiktif)", User.Role.PJ_KESWA, User.ApprovalStatus.APPROVED, "Puskesmas Kecamatan Cilandak", "NakesSijara2026!")
        mk_user("nakes1@sijara.local", "Ns. Raka Nakes (Fiktif)", User.Role.NAKES, User.ApprovalStatus.APPROVED, "Puskesmas Kecamatan Cilandak", "NakesSijara2026!")
        mk_user("nakes2@sijara.local", "Bd. Dina Nakes (Fiktif)", User.Role.NAKES, User.ApprovalStatus.APPROVED, "Puskesmas Kecamatan Cilandak", "NakesSijara2026!")
        g1 = mk_user("guru1.smpa@sijara.local", "Ibu Sari Guru BK (Fiktif)", User.Role.GURU, User.ApprovalStatus.APPROVED, "SMP A (Fiktif)", "GuruSijara2026!", schools["SMP A (Fiktif)"])
        g2 = mk_user("guru2.smpa@sijara.local", "Bapak Hendra Guru BK (Fiktif)", User.Role.GURU, User.ApprovalStatus.APPROVED, "SMP A (Fiktif)", "GuruSijara2026!", schools["SMP A (Fiktif)"])
        g3 = mk_user("guru.smaa@sijara.local", "Ibu Ratna Guru BK (Fiktif)", User.Role.GURU, User.ApprovalStatus.APPROVED, "SMA A (Fiktif)", "GuruSijara2026!", schools["SMA A (Fiktif)"])
        mk_user("pending.guru@sijara.local", "Ibu Maya Pending (Fiktif)", User.Role.GURU, User.ApprovalStatus.PENDING, "SMP B (Fiktif)", "PendingSijara2026!", schools["SMP B (Fiktif)"])
        mk_user("rejected.user@sijara.local", "Budi Ditolak (Fiktif)", User.Role.NAKES, User.ApprovalStatus.REJECTED, "Klinik Fiktif", "RejectedSijara2026!")

        for teacher, sch in [(g1, schools["SMP A (Fiktif)"]), (g2, schools["SMP A (Fiktif)"]), (g3, schools["SMA A (Fiktif)"])]:
            SchoolMembership.objects.get_or_create(user=teacher, school=sch, defaults={"assigned_by": admin})

        period, _ = ReportingPeriod.objects.get_or_create(
            code="2026-Y",
            defaults={"year": 2026, "label": "Tahun 2026", "start_date": datetime.date(2026, 1, 1), "end_date": datetime.date(2026, 12, 31)},
        )
        for name, _, _, _, cnt in schools_spec:
            TargetSet.objects.get_or_create(
                school=schools[name], period=period, instrument_code="MMYS_10_18",
                defaults={"mode": TargetSet.Mode.AGGREGATE, "target_count": cnt},
            )

        if Participant.objects.count() < 30:
            school_list = list(schools.values())
            grade_by_level = {"SD": 6, "SMP": 8, "SMA": 11, "SMK": 11}
            for idx in range(1, 33):
                sch = school_list[(idx - 1) % len(school_list)]
                nik_val = f"317406100112{idx:04d}" if idx % 3 != 0 else None  # 1/3 tanpa NIK
                addr_val = "" if idx % 4 == 0 else f"Jl. Simulasi No. {idx}, Cilandak"  # 1/4 alamat belum lengkap
                create_participant_with_enrollment(
                    actor=admin,
                    full_name=f"Siswa Sintetis {idx:02d} (Fiktif)",
                    school=sch,
                    grade=grade_by_level.get(sch.level, 8),
                    nik_plain=nik_val,
                    address_text=addr_val,
                )

        record_audit(actor=admin, action="system.seed_s1_demo", summary="Menjalankan seed_s1_demo (32 peserta sintetis)")
        self.stdout.write(self.style.SUCCESS("seed_s1_demo selesai (100% data fiktif)."))
