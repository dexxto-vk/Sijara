"""External Append-Only Tamper-Evident Deletion Ledger with HMAC-SHA256 & Independent Checkpoint (SIJARA v0.8.2).

Stored independently of the database snapshot so permanent retention deletions survive restoration
of an older database backup. Uses a dedicated DELETION_LEDGER_HMAC_KEY (5th distinct key).
Never stores clinical notes, screening answers, plaintext NIK, or unnecessary personal data.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import stat
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError

GENESIS_HASH = "GENESIS"
LEDGER_SCHEMA_VERSION = "1.0"


def _canonical_json_bytes(payload: dict) -> bytes:
    """Deterministic canonical JSON serialization before HMAC-SHA256 signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _get_active_hmac_key_pair() -> tuple[str, bytes]:
    key_id = (getattr(settings, "DELETION_LEDGER_HMAC_KEY_ID", "lk1") or "lk1").strip()
    raw = getattr(settings, "DELETION_LEDGER_HMAC_KEY", "") or os.environ.get("DELETION_LEDGER_HMAC_KEY", "")
    if not raw or not str(raw).strip():
        raise ValidationError("DELETION_LEDGER_HMAC_KEY wajib dikonfigurasi (fail-closed).")
    return key_id, str(raw).encode("utf-8")


def _get_all_hmac_keys() -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    active_id, active_key = _get_active_hmac_key_pair()
    keys[active_id] = active_key

    prev_raw = getattr(settings, "DELETION_LEDGER_HMAC_KEY_PREVIOUS", "") or os.environ.get(
        "DELETION_LEDGER_HMAC_KEY_PREVIOUS", ""
    )
    for item in (prev_raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            kid, kval = item.split(":", 1)
            keys[kid.strip()] = kval.strip().encode("utf-8")
        else:
            keys["prev"] = item.encode("utf-8")
    return keys


def _compute_hmac(payload: dict, key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _canonical_json_bytes(payload), hashlib.sha256).hexdigest()


def get_default_ledger_path() -> Path:
    return Path(
        getattr(
            settings,
            "DELETION_LEDGER_PATH",
            Path(settings.PRIVATE_STORAGE_ROOT) / "governance" / "deletion_ledger.jsonl",
        )
    )


def get_default_checkpoint_path() -> Path:
    return Path(
        getattr(
            settings,
            "DELETION_LEDGER_CHECKPOINT_PATH",
            Path(settings.PRIVATE_STORAGE_ROOT) / "governance_checkpoints" / "deletion_ledger.checkpoint.json",
        )
    )


def _entry_signing_body(entry: dict) -> dict:
    return {
        "entry_id": entry["entry_id"],
        "seq": entry["seq"],
        "timestamp_utc": entry["timestamp_utc"],
        "entity_type": entry["entity_type"],
        "record_id": entry["record_id"],
        "event_type": entry["event_type"],
        "reason_ref": entry["reason_ref"],
        "prev_hash": entry["prev_hash"],
        "key_id": entry["key_id"],
    }


def _checkpoint_signing_body(cp: dict) -> dict:
    return {
        "schema_version": cp["schema_version"],
        "last_verified_seq": cp["last_verified_seq"],
        "last_verified_hash": cp["last_verified_hash"],
        "checkpoint_timestamp_utc": cp["checkpoint_timestamp_utc"],
        "key_id": cp["key_id"],
    }


def _restrict_file_permissions(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def verify_checkpoint_file(checkpoint_path: Path) -> dict:
    """Load and authenticate the independently retained deletion ledger checkpoint (fail-closed)."""
    if not checkpoint_path.exists():
        raise ValidationError(
            f"Checkpoint independen deletion ledger tidak ditemukan: {checkpoint_path} (fail-closed)."
        )
    try:
        cp = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError(f"Format JSON checkpoint deletion ledger rusak: {exc}") from exc

    required = {
        "schema_version",
        "last_verified_seq",
        "last_verified_hash",
        "checkpoint_timestamp_utc",
        "key_id",
        "checkpoint_hmac",
    }
    if not required.issubset(cp.keys()):
        raise ValidationError("Checkpoint deletion ledger tidak lengkap (field wajib hilang).")

    keys = _get_all_hmac_keys()
    kid = cp["key_id"]
    if kid not in keys:
        raise ValidationError(f"Kunci HMAC checkpoint '{kid}' tidak ditemukan (fail-closed).")

    expected = _compute_hmac(_checkpoint_signing_body(cp), keys[kid])
    if not hmac.compare_digest(expected, str(cp["checkpoint_hmac"])):
        raise ValidationError("Verifikasi HMAC-SHA256 checkpoint deletion ledger gagal (indikasi manipulasi).")

    return cp


def _write_checkpoint(
    *,
    checkpoint_path: Path,
    last_verified_seq: int,
    last_verified_hash: str,
    timestamp_utc: str | None = None,
) -> dict:
    key_id, key_bytes = _get_active_hmac_key_pair()
    ts = timestamp_utc or datetime.datetime.now(datetime.UTC).isoformat()
    body = {
        "schema_version": LEDGER_SCHEMA_VERSION,
        "last_verified_seq": int(last_verified_seq),
        "last_verified_hash": last_verified_hash,
        "checkpoint_timestamp_utc": ts,
        "key_id": key_id,
    }
    cp = {**body, "checkpoint_hmac": _compute_hmac(body, key_bytes)}
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = checkpoint_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(cp, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, checkpoint_path)
    _restrict_file_permissions(checkpoint_path)
    return cp


def verify_deletion_ledger(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
    require_checkpoint: bool = True,
) -> dict:
    """
    Verify every entry in the external JSONL deletion ledger (fail-closed):
    - Unique entry_id
    - Strictly monotonic sequence numbers starting at 1 (no gaps, duplicates, or reordering)
    - Valid prev_hash hash-chaining from GENESIS
    - Valid HMAC-SHA256 signature per entry
    - Independent checkpoint authentication & exact match on (last_verified_seq, last_verified_hash)
      to detect tail truncation or stale/modified checkpoints.
    """
    lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
    cpath = Path(checkpoint_path) if checkpoint_path is not None else get_default_checkpoint_path()

    if not lpath.exists():
        raise ValidationError(f"External deletion ledger tidak ditemukan: {lpath} (fail-closed).")

    keys = _get_all_hmac_keys()
    raw_lines = [ln for ln in lpath.read_text(encoding="utf-8").splitlines() if ln.strip()]

    entries: list[dict] = []
    seen_ids: set[str] = set()
    expected_seq = 1
    expected_prev_hash = GENESIS_HASH

    required_fields = {
        "entry_id",
        "seq",
        "timestamp_utc",
        "entity_type",
        "record_id",
        "event_type",
        "reason_ref",
        "prev_hash",
        "entry_hmac",
        "key_id",
    }

    for line_num, line in enumerate(raw_lines, start=1):
        try:
            entry = json.loads(line)
        except Exception as exc:
            raise ValidationError(f"Baris {line_num} pada deletion ledger bukan JSON valid: {exc}") from exc

        if not isinstance(entry, dict) or not required_fields.issubset(entry.keys()):
            raise ValidationError(f"Baris {line_num} pada deletion ledger tidak memiliki seluruh field wajib.")

        eid = str(entry["entry_id"])
        if not eid or eid in seen_ids:
            raise ValidationError(f"Duplikasi atau entry_id kosong pada baris {line_num} deletion ledger.")
        seen_ids.add(eid)

        seq = entry["seq"]
        if not isinstance(seq, int) or seq != expected_seq:
            raise ValidationError(
                f"Urutan sequence deletion ledger tidak valid pada baris {line_num}: "
                f"diharapkan {expected_seq}, ditemukan {seq} (indikasi penghapusan/pengubahan urutan/duplikasi)."
            )

        if entry["prev_hash"] != expected_prev_hash:
            raise ValidationError(
                f"Rantai prev_hash deletion ledger putus pada seq={seq} (indikasi modifikasi/penghapusan entri)."
            )

        kid = str(entry["key_id"])
        if kid not in keys:
            raise ValidationError(f"Kunci HMAC '{kid}' pada seq={seq} tidak dikenali (fail-closed).")

        expected_hmac = _compute_hmac(_entry_signing_body(entry), keys[kid])
        if not hmac.compare_digest(expected_hmac, str(entry["entry_hmac"])):
            raise ValidationError(
                f"Verifikasi HMAC-SHA256 deletion ledger gagal pada seq={seq} (entri dimodifikasi atau kunci salah)."
            )

        entries.append(entry)
        expected_prev_hash = str(entry["entry_hmac"])
        expected_seq += 1

    last_seq = len(entries)
    last_hash = expected_prev_hash

    cp_data = None
    if require_checkpoint:
        cp_data = verify_checkpoint_file(cpath)
        if cp_data["last_verified_seq"] != last_seq or cp_data["last_verified_hash"] != last_hash:
            raise ValidationError(
                f"Inkonsistensi antara deletion ledger (seq={last_seq}) dan checkpoint independen "
                f"(seq={cp_data['last_verified_seq']}): indikasi pemotongan akhir ledger (truncation) atau checkpoint usang."
            )

    return {
        "verified": True,
        "entry_count": last_seq,
        "last_seq": last_seq,
        "last_hash": last_hash,
        "entries": entries,
        "checkpoint": cp_data,
    }


def append_deletion_entries(
    *,
    items: list[dict],
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Append one or more verified deletion records to the external JSONL ledger and atomically update
    the independently retained checkpoint.
    Each item requires: entity_type, record_id, event_type, reason_ref (optional timestamp_utc).
    """
    if not items:
        return {"appended": 0, "last_seq": 0, "last_hash": GENESIS_HASH}

    lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
    cpath = Path(checkpoint_path) if checkpoint_path is not None else get_default_checkpoint_path()
    key_id, key_bytes = _get_active_hmac_key_pair()

    if lpath.exists() and lpath.stat().st_size > 0:
        state = verify_deletion_ledger(
            ledger_path=lpath,
            checkpoint_path=cpath,
            require_checkpoint=cpath.exists(),
        )
        next_seq = state["last_seq"] + 1
        prev_hash = state["last_hash"]
    else:
        lpath.parent.mkdir(parents=True, exist_ok=True)
        next_seq = 1
        prev_hash = GENESIS_HASH

    new_lines: list[str] = []
    appended_entries: list[dict] = []
    for item in items:
        ts = item.get("timestamp_utc") or datetime.datetime.now(datetime.UTC).isoformat()
        body = {
            "entry_id": str(uuid.uuid4()),
            "seq": next_seq,
            "timestamp_utc": ts,
            "entity_type": str(item["entity_type"]),
            "record_id": str(item["record_id"]),
            "event_type": str(item["event_type"]),
            "reason_ref": str(item["reason_ref"])[:160],
            "prev_hash": prev_hash,
            "key_id": key_id,
        }
        entry_hmac = _compute_hmac(body, key_bytes)
        entry = {**body, "entry_hmac": entry_hmac}
        new_lines.append(json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        appended_entries.append(entry)
        prev_hash = entry_hmac
        next_seq += 1

    with lpath.open("a", encoding="utf-8") as fh:
        for ln in new_lines:
            fh.write(ln + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    _restrict_file_permissions(lpath)

    cp = _write_checkpoint(
        checkpoint_path=cpath,
        last_verified_seq=next_seq - 1,
        last_verified_hash=prev_hash,
    )
    return {
        "appended": len(appended_entries),
        "last_seq": next_seq - 1,
        "last_hash": prev_hash,
        "entries": appended_entries,
        "checkpoint": cp,
    }


def sync_deletion_manifests_to_ledger(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Crash-consistent, idempotent outbox synchronizer (DB DeletionManifest -> External JSONL Ledger + Checkpoint).
    Ensures a committed DB purge can NEVER be silently omitted from the external ledger even if a crash
    occurred immediately after DB commit and before filesystem write.
    """
    from apps.retention.crypto import sha256_hex
    from apps.retention.models import DeletionManifest

    lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
    cpath = Path(checkpoint_path) if checkpoint_path is not None else get_default_checkpoint_path()

    existing_keys: set[tuple[str, str]] = set()
    if lpath.exists() and lpath.stat().st_size > 0:
        state = verify_deletion_ledger(
            ledger_path=lpath,
            checkpoint_path=cpath,
            require_checkpoint=cpath.exists(),
        )
        for e in state["entries"]:
            existing_keys.add((str(e["entity_type"]).upper(), str(e["record_id"])))

    missing_items: list[dict] = []
    for dm in DeletionManifest.objects.all().order_by("created_at", "id"):
        pe = dm.purged_entities or {}
        expected_sha = sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8"))
        if dm.manifest_sha256 != expected_sha:
            raise ValidationError(
                f"Sinkronisasi ledger diblokir: DeletionManifest {dm.manifest_code} memiliki SHA-256 tidak valid."
            )
        ref = dm.manifest_code
        ts = dm.created_at.astimezone(datetime.UTC).isoformat()
        for etype, field in (
            ("SCREENING_RECORD", "screenings"),
            ("SCREENING_RESULT", "screening_results"),
            ("RISK_INDICATOR", "risk_indicators"),
        ):
            for rid in pe.get(field, []):
                key = (etype, str(rid))
                if key not in existing_keys:
                    existing_keys.add(key)
                    missing_items.append({
                        "entity_type": etype,
                        "record_id": str(rid),
                        "event_type": "RETENTION_PURGE",
                        "reason_ref": ref,
                        "timestamp_utc": ts,
                    })

    if not missing_items:
        return {"synced": 0, "already_in_sync": True}

    res = append_deletion_entries(items=missing_items, ledger_path=lpath, checkpoint_path=cpath)
    return {"synced": res["appended"], "last_seq": res["last_seq"], "already_in_sync": False}


def recover_checkpoint_from_committed_db(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Recover from a crash occurring AFTER JSONL ledger append and BEFORE checkpoint update.
    NEVER trusts an unverified ledger: verifies every entry's HMAC + hash chain AND confirms every
    uncheckpointed tail entry matches a committed, SHA-256-verified DB DeletionManifest before advancing checkpoint.
    """
    from apps.retention.crypto import sha256_hex
    from apps.retention.models import DeletionManifest

    lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
    cpath = Path(checkpoint_path) if checkpoint_path is not None else get_default_checkpoint_path()

    # 1. Verify HMAC, sequence, and hash chain of entire ledger (without checkpoint match yet)
    ledger_state = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath, require_checkpoint=False)
    old_seq = 0
    if cpath.exists():
        cp = verify_checkpoint_file(cpath)
        old_seq = int(cp["last_verified_seq"])
        if ledger_state["last_seq"] < old_seq:
            raise ValidationError(
                "Pemulihan checkpoint ditolak: ledger lebih pendek dari checkpoint (indikasi truncation)."
            )

    # 2. Build authoritative set of committed DB DeletionManifest IDs
    committed_ids: set[tuple[str, str]] = set()
    for dm in DeletionManifest.objects.all():
        pe = dm.purged_entities or {}
        if dm.manifest_sha256 != sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8")):
            raise ValidationError(f"DeletionManifest {dm.manifest_code} rusak; pemulihan dibatalkan.")
        for etype, field in (
            ("SCREENING_RECORD", "screenings"),
            ("SCREENING_RESULT", "screening_results"),
            ("RISK_INDICATOR", "risk_indicators"),
        ):
            for rid in pe.get(field, []):
                committed_ids.add((etype, str(rid)))

    # 3. Every tail entry beyond old_seq MUST be backed by a committed DB DeletionManifest
    tail_entries = [e for e in ledger_state["entries"] if int(e["seq"]) > old_seq]
    for e in tail_entries:
        if (str(e["entity_type"]).upper(), str(e["record_id"])) not in committed_ids:
            raise ValidationError(
                f"Pemulihan checkpoint ditolak: entri seq={e['seq']} ({e['record_id']}) tidak didukung "
                "oleh DeletionManifest yang ter-commit di database."
            )

    new_cp = _write_checkpoint(
        checkpoint_path=cpath,
        last_verified_seq=ledger_state["last_seq"],
        last_verified_hash=ledger_state["last_hash"],
    )
    return {
        "recovered": True,
        "previous_seq": old_seq,
        "new_seq": ledger_state["last_seq"],
        "checkpoint": new_cp,
    }
