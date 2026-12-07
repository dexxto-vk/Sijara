"""External Append-Only Tamper-Evident Deletion Ledger with Cross-Process Locking,
Two-Phase Write-Ahead Intent Protocol, HMAC-SHA256 & Independent Checkpoint (SIJARA v0.8.3).

Stored strictly OUTSIDE both the database backup snapshot and PRIVATE_STORAGE_ROOT so permanent
retention deletions survive restoration of an older snapshot even if the origin database is lost.
Uses dedicated DELETION_LEDGER_HMAC_KEY (5th distinct cryptographic key).
Never stores clinical notes, screening answers, plaintext NIK, or unnecessary personal data.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import json
import os
import shutil
import stat
import threading
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError

from config.settings.crypto_keys import (
    ImproperlyConfigured,
    resolve_ops_key,
    resolve_previous_domain_keys,
)

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

GENESIS_HASH = "GENESIS"
LEDGER_SCHEMA_VERSION = "1.1"

EVENT_RETENTION_PURGE = "RETENTION_PURGE"
EVENT_PURGE_INTENT = "PURGE_INTENT"
EVENT_PURGE_COMMITTED = "PURGE_COMMITTED"
EVENT_PURGE_ABORTED = "PURGE_ABORTED"

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCAL = threading.local()


def _get_thread_lock(lock_key: str) -> threading.RLock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(lock_key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[lock_key] = lock
        return lock


@contextlib.contextmanager
def ledger_file_lock(ledger_path: Path | None = None):
    """
    Re-entrant per-thread + cross-process OS advisory file lock (RLock + flock/msvcrt)
    so concurrent threads or processes (e.g., two retention batches running simultaneously)
    NEVER read the same last sequence number or corrupt the prev_hash chain, while nested
    calls on the same thread never self-deadlock on a second open file description.
    """
    lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
    lpath.parent.mkdir(parents=True, exist_ok=True)
    lock_path = lpath.parent / f"{lpath.name}.lock"
    lock_key = str(lock_path.resolve())
    tlock = _get_thread_lock(lock_key)

    depths: dict[str, int] = getattr(_THREAD_LOCAL, "depths", None)
    if depths is None:
        depths = {}
        _THREAD_LOCAL.depths = depths

    with tlock:
        depth = depths.get(lock_key, 0)
        if depth > 0:
            depths[lock_key] = depth + 1
            try:
                yield lock_path
            finally:
                depths[lock_key] = depth
            return

        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        depths[lock_key] = 1
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            elif msvcrt is not None:  # pragma: no cover - Windows
                deadline = time.monotonic() + 30.0
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if time.monotonic() > deadline:
                            raise ValidationError("Timeout memperoleh kunci lintas-proses deletion ledger.") from exc
                        time.sleep(0.02)
            yield lock_path
        finally:
            depths[lock_key] = 0
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                elif msvcrt is not None:  # pragma: no cover - Windows
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            finally:
                os.close(fd)


def _canonical_json_bytes(payload: dict) -> bytes:
    """Deterministic canonical JSON serialization before HMAC-SHA256 signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _get_active_hmac_key_pair() -> tuple[str, bytes]:
    key_id = (getattr(settings, "DELETION_LEDGER_HMAC_KEY_ID", "lk1") or "lk1").strip()
    raw = getattr(settings, "DELETION_LEDGER_HMAC_KEY", "") or os.environ.get("DELETION_LEDGER_HMAC_KEY", "")
    if not raw or not str(raw).strip():
        try:
            raw = resolve_ops_key(os.environ, "DELETION_LEDGER_HMAC_KEY")
        except ImproperlyConfigured as exc:
            raise ValidationError(str(exc)) from exc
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
    for idx, item in enumerate((prev_raw or "").split(","), start=1):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            kid, kval = item.split(":", 1)
            keys[kid.strip()] = kval.strip().encode("utf-8")
        else:
            keys[f"prev{idx}"] = item.encode("utf-8")

    env_snapshot = {
        "DELETION_LEDGER_HMAC_KEY_PREVIOUS": str(prev_raw or ""),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    for idx, (kid, kval) in enumerate(
        resolve_previous_domain_keys(env_snapshot, "DELETION_LEDGER_HMAC_KEY"), start=1
    ):
        target_id = kid or f"mprev{idx}"
        if target_id not in keys:
            keys[target_id] = kval.encode("utf-8")
    return keys


def _compute_hmac(payload: dict, key_bytes: bytes) -> str:
    return hmac.new(key_bytes, _canonical_json_bytes(payload), hashlib.sha256).hexdigest()


def get_default_ledger_path() -> Path:
    default_dir = getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance")
    return Path(getattr(settings, "DELETION_LEDGER_PATH", Path(default_dir) / "deletion_ledger.jsonl"))


def get_default_checkpoint_path() -> Path:
    default_dir = getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance")
    return Path(
        getattr(
            settings,
            "DELETION_LEDGER_CHECKPOINT_PATH",
            Path(default_dir) / "checkpoints" / "deletion_ledger.checkpoint.json",
        )
    )


def get_legacy_ledger_path() -> Path:
    """Legacy v0.8.2 default path inside PRIVATE_STORAGE_ROOT (for upgrade verification & migration)."""
    return Path(settings.PRIVATE_STORAGE_ROOT) / "governance" / "deletion_ledger.jsonl"


def get_legacy_checkpoint_path() -> Path:
    """Legacy v0.8.2 default checkpoint path inside PRIVATE_STORAGE_ROOT."""
    return Path(settings.PRIVATE_STORAGE_ROOT) / "governance_checkpoints" / "deletion_ledger.checkpoint.json"


def resolve_ledger_paths(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> tuple[Path, Path, bool]:
    """
    Resolve active ledger & checkpoint paths with transparent upgrade fallback for legacy v0.8.2 installations.
    Returns (resolved_ledger_path, resolved_checkpoint_path, used_legacy_fallback).
    """
    if ledger_path is not None or checkpoint_path is not None:
        lpath = Path(ledger_path) if ledger_path is not None else get_default_ledger_path()
        cpath = Path(checkpoint_path) if checkpoint_path is not None else get_default_checkpoint_path()
        return lpath, cpath, False

    new_l = get_default_ledger_path()
    new_c = get_default_checkpoint_path()
    if new_l.exists() or new_c.exists():
        return new_l, new_c, False

    leg_l = get_legacy_ledger_path()
    leg_c = get_legacy_checkpoint_path()
    if leg_l.exists() or leg_c.exists():
        return leg_l, leg_c, True

    return new_l, new_c, False


def is_path_inside_directory(candidate: Path, directory: Path) -> bool:
    try:
        candidate.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def migrate_legacy_ledger_to_external(
    *,
    legacy_ledger_path: Path | None = None,
    legacy_checkpoint_path: Path | None = None,
    target_ledger_path: Path | None = None,
    target_checkpoint_path: Path | None = None,
) -> dict:
    """
    Safely verify and copy a legacy v0.8.2 ledger & checkpoint from inside PRIVATE_STORAGE_ROOT
    to the new external_governance location outside PRIVATE_STORAGE_ROOT. Idempotent and fail-closed.
    """
    src_l = Path(legacy_ledger_path) if legacy_ledger_path is not None else get_legacy_ledger_path()
    src_c = Path(legacy_checkpoint_path) if legacy_checkpoint_path is not None else get_legacy_checkpoint_path()
    dst_l = Path(target_ledger_path) if target_ledger_path is not None else get_default_ledger_path()
    dst_c = Path(target_checkpoint_path) if target_checkpoint_path is not None else get_default_checkpoint_path()

    if not src_l.exists():
        return {"migrated": False, "reason": "no_legacy_ledger_found"}

    # Verify legacy ledger & checkpoint BEFORE migrating (fail-closed)
    src_state = verify_deletion_ledger(ledger_path=src_l, checkpoint_path=src_c, require_checkpoint=True)

    if dst_l.exists():
        dst_state = verify_deletion_ledger(ledger_path=dst_l, checkpoint_path=dst_c, require_checkpoint=True)
        if dst_state["last_seq"] >= src_state["last_seq"] and dst_state["last_hash"] == src_state["last_hash"]:
            return {"migrated": False, "already_migrated": True, "last_seq": dst_state["last_seq"]}
        raise ValidationError(
            "Ledger eksternal tujuan sudah ada dengan riwayat berbeda dari ledger legacy; "
            "diperlukan rekonsiliasi manual sebelum migrasi."
        )

    with ledger_file_lock(dst_l):
        dst_l.parent.mkdir(parents=True, exist_ok=True)
        dst_c.parent.mkdir(parents=True, exist_ok=True)
        tmp_l = dst_l.with_suffix(".migrating.tmp")
        tmp_c = dst_c.with_suffix(".migrating.tmp")
        shutil.copy2(src_l, tmp_l)
        shutil.copy2(src_c, tmp_c)
        with tmp_l.open("r+b") as fh:
            os.fsync(fh.fileno())
        with tmp_c.open("r+b") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp_l, dst_l)
        os.replace(tmp_c, dst_c)
        _restrict_file_permissions(dst_l)
        _restrict_file_permissions(dst_c)

    verified = verify_deletion_ledger(ledger_path=dst_l, checkpoint_path=dst_c, require_checkpoint=True)
    return {
        "migrated": True,
        "source_ledger": str(src_l),
        "target_ledger": str(dst_l),
        "target_checkpoint": str(dst_c),
        "last_seq": verified["last_seq"],
        "last_hash": verified["last_hash"],
    }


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


def _fsync_parent_dir(path: Path) -> None:
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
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
    tmp_path = checkpoint_path.with_suffix(f".{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(cp, indent=2, sort_keys=True))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, checkpoint_path)
    _fsync_parent_dir(checkpoint_path)
    _restrict_file_permissions(checkpoint_path)
    return cp


def verify_deletion_ledger(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
    require_checkpoint: bool = True,
    fail_on_unresolved_intents: bool = True,
) -> dict:
    """
    Verify every entry in the external JSONL deletion ledger (fail-closed):
    - Unique entry_id
    - Strictly monotonic sequence numbers starting at 1 (no gaps, duplicates, or reordering)
    - Valid prev_hash hash-chaining from GENESIS
    - Valid HMAC-SHA256 signature per entry
    - Independent checkpoint authentication & exact match on (last_verified_seq, last_verified_hash)
      to detect tail truncation or stale/modified checkpoints
    - Zero unresolved PURGE_INTENT entries when fail_on_unresolved_intents=True (proving deletion
      history completeness even without access to the origin database).
    """
    lpath, cpath, used_legacy = resolve_ledger_paths(ledger_path=ledger_path, checkpoint_path=checkpoint_path)

    if not lpath.exists():
        raise ValidationError(f"External deletion ledger tidak ditemukan: {lpath} (fail-closed).")

    keys = _get_all_hmac_keys()
    raw_lines = [ln for ln in lpath.read_text(encoding="utf-8").splitlines() if ln.strip()]

    entries: list[dict] = []
    seen_ids: set[str] = set()
    open_intents: dict[str, dict] = {}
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

        ev = str(entry["event_type"]).upper()
        rid = str(entry["record_id"])
        if ev == EVENT_PURGE_INTENT:
            open_intents[rid] = entry
        elif ev in {EVENT_PURGE_COMMITTED, EVENT_PURGE_ABORTED}:
            open_intents.pop(rid, None)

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

    if fail_on_unresolved_intents and open_intents:
        unresolved_list = ", ".join(sorted(open_intents.keys()))
        raise ValidationError(
            f"Deletion ledger memiliki PURGE_INTENT yang belum selesai ({unresolved_list}): "
            "kelengkapan riwayat penghapusan belum dapat dibuktikan (fail-closed). "
            "Jalankan rekonsiliasi --sync-ledger terhadap database asal sebelum restore."
        )

    return {
        "verified": True,
        "entry_count": last_seq,
        "last_seq": last_seq,
        "last_hash": last_hash,
        "entries": entries,
        "checkpoint": cp_data,
        "unresolved_intents": list(open_intents.values()),
        "used_legacy_path": used_legacy,
        "ledger_path": str(lpath),
        "checkpoint_path": str(cpath),
    }



def _database_has_prior_purge_history() -> bool:
    """
    Detect whether the connected database already records prior permanent purge history
    (DeletionManifest rows or purge.completed / backup.reconciliation_applied LifecycleEvents).
    Fails closed (raises ValidationError) if database history cannot be queried and proven empty.
    """
    from django.db import DatabaseError

    from apps.retention.models import DeletionManifest, LifecycleEvent

    try:
        if DeletionManifest.objects.exists():
            return True
        if LifecycleEvent.objects.filter(
            event_type__in=["purge.completed", "backup.reconciliation_applied"]
        ).exists():
            return True
        return False
    except DatabaseError as exc:
        raise ValidationError(
            "Append deletion ledger diblokir (fail-closed): pemeriksaan riwayat purge pada database "
            f"gagal ({type(exc).__name__}: {exc}). Menolak memulai rantai GENESIS baru karena "
            "ketiadaan riwayat purge sebelumnya tidak dapat dibuktikan."
        ) from exc


def _append_entries_unlocked(
    *,
    items: list[dict],
    lpath: Path,
    cpath: Path,
    update_checkpoint: bool = True,
    allow_open_intents: bool = True,
    allow_reconstruct_from_db: bool = False,
) -> dict:
    """Internal append helper — MUST ONLY be called while holding ledger_file_lock(lpath)."""
    if not items:
        return {"appended": 0, "last_seq": 0, "last_hash": GENESIS_HASH, "entries": [], "checkpoint": None}

    key_id, key_bytes = _get_active_hmac_key_pair()

    ledger_exists = lpath.exists()
    checkpoint_exists = cpath.exists()

    if not ledger_exists and not checkpoint_exists:
        if not allow_reconstruct_from_db and _database_has_prior_purge_history():
            raise ValidationError(
                "Append deletion ledger diblokir (fail-closed): berkas ledger dan checkpoint "
                "keduanya hilang, namun database mencatat riwayat purge sebelumnya. "
                "Menolak memulai rantai GENESIS baru karena kelengkapan riwayat penghapusan "
                "tidak dapat dibuktikan; lakukan pemulihan terverifikasi terlebih dahulu."
            )
        # Legitimate first initialization ONLY on a fresh installation with zero prior purge history
        lpath.parent.mkdir(parents=True, exist_ok=True)
        next_seq = 1
        prev_hash = GENESIS_HASH
    elif not ledger_exists and checkpoint_exists:
        raise ValidationError(
            f"Append deletion ledger diblokir (fail-closed): berkas ledger hilang ({lpath}) "
            f"sementara checkpoint independen masih ada ({cpath}). "
            "Lakukan pemulihan riwayat terverifikasi sebelum menulis entri baru."
        )
    elif ledger_exists and lpath.stat().st_size == 0:
        raise ValidationError(
            f"Append deletion ledger diblokir (fail-closed): berkas ledger kosong 0 byte ({lpath}) "
            "(indikasi pemotongan/truncation atau inisialisasi tidak sah). "
            "Lakukan pemulihan riwayat terverifikasi sebelum menulis entri baru."
        )
    elif ledger_exists and not checkpoint_exists:
        raise ValidationError(
            f"Append deletion ledger diblokir (fail-closed): checkpoint independen hilang ({cpath}) "
            f"sementara berkas ledger sudah ada ({lpath}). "
            "Jalankan recover_checkpoint_from_committed_db() / reconcile_deletions --sync-ledger terlebih dahulu."
        )
    else:
        # Both non-empty ledger and checkpoint exist -> mandatory full pair verification BEFORE append!
        state = verify_deletion_ledger(
            ledger_path=lpath,
            checkpoint_path=cpath,
            require_checkpoint=True,
            fail_on_unresolved_intents=not allow_open_intents,
        )
        next_seq = state["last_seq"] + 1
        prev_hash = state["last_hash"]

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
    _fsync_parent_dir(lpath)
    _restrict_file_permissions(lpath)

    cp = None
    if update_checkpoint:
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


def append_deletion_entries(
    *,
    items: list[dict],
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
    update_checkpoint: bool = True,
) -> dict:
    """
    Cross-process-safe append of one or more verified deletion records to the external JSONL ledger
    and atomic fsync update of the independently retained checkpoint.
    """
    if not items:
        return {"appended": 0, "last_seq": 0, "last_hash": GENESIS_HASH, "entries": [], "checkpoint": None}

    lpath, cpath, _ = resolve_ledger_paths(ledger_path=ledger_path, checkpoint_path=checkpoint_path)
    with ledger_file_lock(lpath):
        return _append_entries_unlocked(
            items=items,
            lpath=lpath,
            cpath=cpath,
            update_checkpoint=update_checkpoint,
            allow_open_intents=True,
        )


def record_purge_intent(
    *,
    intent_id: str,
    batch_code: str,
    payload_sha256: str,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """Write-ahead durable PURGE_INTENT record BEFORE committing DB deletion."""
    return append_deletion_entries(
        items=[
            {
                "entity_type": "PURGE_BATCH",
                "record_id": intent_id,
                "event_type": EVENT_PURGE_INTENT,
                "reason_ref": f"{batch_code}|{payload_sha256[:32]}",
            }
        ],
        ledger_path=ledger_path,
        checkpoint_path=checkpoint_path,
    )


def record_purge_aborted(
    *,
    intent_id: str,
    batch_code: str,
    reason: str = "db_rollback",
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """Write durable PURGE_ABORTED record when a prepared DB purge rolls back."""
    return append_deletion_entries(
        items=[
            {
                "entity_type": "PURGE_BATCH",
                "record_id": intent_id,
                "event_type": EVENT_PURGE_ABORTED,
                "reason_ref": f"{batch_code}:{reason[:80]}",
            }
        ],
        ledger_path=ledger_path,
        checkpoint_path=checkpoint_path,
    )


def record_purge_committed(
    *,
    intent_id: str,
    batch_code: str,
    entity_items: list[dict],
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
    update_checkpoint: bool = True,
) -> dict:
    """Write durable RETENTION_PURGE entity entries + closing PURGE_COMMITTED entry + checkpoint."""
    all_items = list(entity_items) + [
        {
            "entity_type": "PURGE_BATCH",
            "record_id": intent_id,
            "event_type": EVENT_PURGE_COMMITTED,
            "reason_ref": batch_code,
        }
    ]
    return append_deletion_entries(
        items=all_items,
        ledger_path=ledger_path,
        checkpoint_path=checkpoint_path,
        update_checkpoint=update_checkpoint,
    )


def sync_deletion_manifests_to_ledger(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Crash-consistent, cross-process-safe, idempotent outbox synchronizer:
    1. Recovers any lag between JSONL ledger and checkpoint (if backed by committed DB state).
    2. Resolves any open PURGE_INTENT entries against committed DB DeletionManifest rows
       (emitting missing RETENTION_PURGE + PURGE_COMMITTED if committed, or PURGE_ABORTED if rolled back).
    3. Appends any committed DB DeletionManifest entities missing from the external ledger.
    """
    from apps.retention.crypto import sha256_hex
    from apps.retention.models import DeletionManifest

    lpath, cpath, _ = resolve_ledger_paths(ledger_path=ledger_path, checkpoint_path=checkpoint_path)

    with ledger_file_lock(lpath):
        # 1. Load & verify DB manifests first (fail-closed on any corrupt DB manifest)
        db_manifests_by_batch: dict[str, DeletionManifest] = {}
        committed_entity_keys: set[tuple[str, str]] = set()
        ordered_manifests = list(DeletionManifest.objects.select_related("batch").order_by("created_at", "id"))
        for dm in ordered_manifests:
            pe = dm.purged_entities or {}
            expected_sha = sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8"))
            if dm.manifest_sha256 != expected_sha:
                raise ValidationError(
                    f"Sinkronisasi ledger diblokir: DeletionManifest {dm.manifest_code} memiliki SHA-256 tidak valid."
                )
            if dm.batch_id:
                db_manifests_by_batch[dm.batch.batch_code] = dm
            for etype, field in (
                ("SCREENING_RECORD", "screenings"),
                ("SCREENING_RESULT", "screening_results"),
                ("RISK_INDICATOR", "risk_indicators"),
            ):
                for rid in pe.get(field, []):
                    committed_entity_keys.add((etype, str(rid)))

        # 2. Verify existing ledger chain (without requiring checkpoint match yet, so crash-before-checkpoint can recover)
        existing_entity_keys: set[tuple[str, str]] = set()
        open_intents: list[dict] = []
        checkpoint_recovered = False

        if (not lpath.exists() or lpath.stat().st_size == 0) and cpath.exists():
            raise ValidationError(
                f"Sinkronisasi diblokir (fail-closed): berkas ledger hilang/kosong ({lpath}) "
                f"sementara checkpoint independen masih ada ({cpath}). "
                "Menolak memulai rantai baru di atas riwayat checkpoint yang sudah ada."
            )

        if lpath.exists() and lpath.stat().st_size > 0:
            ledger_state = verify_deletion_ledger(
                ledger_path=lpath,
                checkpoint_path=cpath,
                require_checkpoint=False,
                fail_on_unresolved_intents=False,
            )
            open_intents = list(ledger_state["unresolved_intents"])
            for e in ledger_state["entries"]:
                if str(e["event_type"]).upper() == EVENT_RETENTION_PURGE:
                    existing_entity_keys.add((str(e["entity_type"]).upper(), str(e["record_id"])))

            # If checkpoint is missing or lags behind JSONL (crash between JSONL append and checkpoint update),
            # verify every uncheckpointed RETENTION_PURGE entry is backed by a committed DB DeletionManifest.
            old_seq = 0
            if cpath.exists():
                cp = verify_checkpoint_file(cpath)
                old_seq = int(cp["last_verified_seq"])
                if ledger_state["last_seq"] < old_seq:
                    raise ValidationError(
                        "Sinkronisasi ditolak: ledger lebih pendek dari checkpoint (indikasi truncation)."
                    )
            if not cpath.exists() or ledger_state["last_seq"] > old_seq:
                for entry in ledger_state["entries"][old_seq:]:
                    ev = str(entry["event_type"]).upper()
                    if ev == EVENT_RETENTION_PURGE:
                        key = (str(entry["entity_type"]).upper(), str(entry["record_id"]))
                        if key not in committed_entity_keys:
                            raise ValidationError(
                                f"Sinkronisasi ditolak: entri seq={entry['seq']} ({key}) tidak ditemukan pada DeletionManifest DB."
                            )
                _write_checkpoint(
                    checkpoint_path=cpath,
                    last_verified_seq=ledger_state["last_seq"],
                    last_verified_hash=ledger_state["last_hash"],
                )
                checkpoint_recovered = True

        # 3. Build missing entity entries + intent resolutions idempotently
        to_append: list[dict] = []
        resolved_batches: set[str] = set()

        for intent in open_intents:
            intent_id = str(intent["record_id"])
            batch_code = str(intent["reason_ref"]).split("|", 1)[0].strip()
            dm = db_manifests_by_batch.get(batch_code)
            if dm is not None:
                pe = dm.purged_entities or {}
                ts = dm.created_at.astimezone(datetime.UTC).isoformat()
                for etype, field in (
                    ("SCREENING_RECORD", "screenings"),
                    ("SCREENING_RESULT", "screening_results"),
                    ("RISK_INDICATOR", "risk_indicators"),
                ):
                    for rid in pe.get(field, []):
                        key = (etype, str(rid))
                        if key not in existing_entity_keys:
                            existing_entity_keys.add(key)
                            to_append.append({
                                "entity_type": etype,
                                "record_id": str(rid),
                                "event_type": EVENT_RETENTION_PURGE,
                                "reason_ref": dm.manifest_code,
                                "timestamp_utc": ts,
                            })
                to_append.append({
                    "entity_type": "PURGE_BATCH",
                    "record_id": intent_id,
                    "event_type": EVENT_PURGE_COMMITTED,
                    "reason_ref": batch_code,
                    "timestamp_utc": ts,
                })
                resolved_batches.add(batch_code)
            else:
                # Transaction rolled back or crashed before DB commit -> explicitly close as PURGE_ABORTED
                to_append.append({
                    "entity_type": "PURGE_BATCH",
                    "record_id": intent_id,
                    "event_type": EVENT_PURGE_ABORTED,
                    "reason_ref": f"{batch_code}:recovered_uncommitted",
                })

        for dm in ordered_manifests:
            pe = dm.purged_entities or {}
            ref = dm.manifest_code
            ts = dm.created_at.astimezone(datetime.UTC).isoformat()
            for etype, field in (
                ("SCREENING_RECORD", "screenings"),
                ("SCREENING_RESULT", "screening_results"),
                ("RISK_INDICATOR", "risk_indicators"),
            ):
                for rid in pe.get(field, []):
                    key = (etype, str(rid))
                    if key not in existing_entity_keys:
                        existing_entity_keys.add(key)
                        to_append.append({
                            "entity_type": etype,
                            "record_id": str(rid),
                            "event_type": EVENT_RETENTION_PURGE,
                            "reason_ref": ref,
                            "timestamp_utc": ts,
                        })

        if not to_append:
            return {
                "synced": 0,
                "resolved_intents": 0,
                "checkpoint_recovered": checkpoint_recovered,
                "already_in_sync": not checkpoint_recovered,
            }

        res = _append_entries_unlocked(
            items=to_append,
            lpath=lpath,
            cpath=cpath,
            update_checkpoint=True,
            allow_open_intents=True,
            allow_reconstruct_from_db=True,
        )
        return {
            "synced": res["appended"],
            "resolved_intents": len(open_intents),
            "checkpoint_recovered": checkpoint_recovered,
            "last_seq": res["last_seq"],
            "already_in_sync": False,
        }


def recover_checkpoint_from_committed_db(
    *,
    ledger_path: Path | None = None,
    checkpoint_path: Path | None = None,
) -> dict:
    """
    Recover from a crash occurring AFTER JSONL ledger append and BEFORE checkpoint update.
    NEVER trusts an unverified ledger: verifies every entry's HMAC + hash chain AND confirms every
    uncheckpointed tail RETENTION_PURGE entry matches a committed, SHA-256-verified DB DeletionManifest
    before advancing the checkpoint.
    """
    from apps.retention.crypto import sha256_hex
    from apps.retention.models import DeletionManifest

    lpath, cpath, _ = resolve_ledger_paths(ledger_path=ledger_path, checkpoint_path=checkpoint_path)

    with ledger_file_lock(lpath):
        ledger_state = verify_deletion_ledger(
            ledger_path=lpath,
            checkpoint_path=cpath,
            require_checkpoint=False,
            fail_on_unresolved_intents=False,
        )
        old_seq = 0
        if cpath.exists():
            cp = verify_checkpoint_file(cpath)
            old_seq = int(cp["last_verified_seq"])
            if ledger_state["last_seq"] < old_seq:
                raise ValidationError(
                    "Pemulihan checkpoint ditolak: ledger lebih pendek dari checkpoint (indikasi truncation)."
                )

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

        for entry in ledger_state["entries"][old_seq:]:
            ev = str(entry["event_type"]).upper()
            if ev == EVENT_RETENTION_PURGE:
                key = (str(entry["entity_type"]).upper(), str(entry["record_id"]))
                if key not in committed_ids:
                    raise ValidationError(
                        f"Pemulihan checkpoint ditolak: entri ledger seq={entry['seq']} ({key}) "
                        "tidak cocok dengan DeletionManifest DB yang ter-commit."
                    )

        new_cp = _write_checkpoint(
            checkpoint_path=cpath,
            last_verified_seq=ledger_state["last_seq"],
            last_verified_hash=ledger_state["last_hash"],
        )
        return {
            "recovered": True,
            "previous_seq": old_seq,
            "recovered_seq": ledger_state["last_seq"],
            "new_seq": ledger_state["last_seq"],
            "checkpoint": new_cp,
        }
