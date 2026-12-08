"""Dedicated AES-256-GCM encryption-at-rest for SIJARA full backups (SIJARA_BKP_V1).

Strictly separated from NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, and MFA_ENCRYPTION_KEY.
Supports unique 96-bit nonces, GCM authentication tag verification, key ID & key rotation,
non-sensitive external JSON manifests, and SHA-256 integrity verification.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import io
import json
import os
import sys
import tarfile
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from config.settings.crypto_keys import (
    ImproperlyConfigured,
    resolve_ops_key,
    resolve_previous_domain_keys,
)
from config.version import BACKUP_SCHEMA_VERSION, SIJARA_VERSION

try:
    from django.conf import settings as django_settings
    from django.core.exceptions import ValidationError
except Exception:  # pragma: no cover - standalone CLI fallback
    django_settings = None

    class ValidationError(ValueError):  # type: ignore[no-redef]
        pass


BACKUP_ENVELOPE_HEADER = b"SIJARA_BKP_V1\n"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _get_setting(name: str, default: str = "") -> str:
    if django_settings is not None and getattr(django_settings, "configured", False):
        val = getattr(django_settings, name, "")
        if val:
            return str(val)
    return os.environ.get(name, default)


def _derive_aes256_key(raw_key: str) -> bytes:
    if not raw_key or not raw_key.strip():
        raise ValidationError("BACKUP_ENCRYPTION_KEY tidak dikonfigurasi atau kosong.")
    return hashlib.sha256(raw_key.encode("utf-8")).digest()


def _get_active_backup_key_pair(
    *,
    key_override: str | None = None,
    key_id_override: str | None = None,
) -> tuple[str, bytes]:
    key_id = (key_id_override or _get_setting("BACKUP_ENCRYPTION_KEY_ID", "bk1") or "bk1").strip()
    if key_override is not None:
        raw = key_override
    else:
        raw = _get_setting("BACKUP_ENCRYPTION_KEY", "")
        if not raw:
            try:
                raw = resolve_ops_key(os.environ, "BACKUP_ENCRYPTION_KEY")
            except ImproperlyConfigured as exc:
                raise ValidationError(str(exc)) from exc
    if not raw:
        raise ValidationError("BACKUP_ENCRYPTION_KEY wajib diatur sebelum enkripsi atau dekripsi backup.")
    return key_id, _derive_aes256_key(raw)


def _get_all_backup_decryption_keys(
    *,
    key_override: str | None = None,
    key_id_override: str | None = None,
    previous_keys_override: str | None = None,
) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    active_id, active_key = _get_active_backup_key_pair(
        key_override=key_override,
        key_id_override=key_id_override,
    )
    keys[active_id] = active_key

    prev_raw = (
        previous_keys_override
        if previous_keys_override is not None
        else _get_setting("BACKUP_ENCRYPTION_KEY_PREVIOUS", "")
    )
    for idx, item in enumerate((prev_raw or "").split(","), start=1):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            kid, kval = item.split(":", 1)
            keys[kid.strip()] = _derive_aes256_key(kval.strip())
        else:
            keys[f"prev{idx}"] = _derive_aes256_key(item)

    if previous_keys_override is None:
        env_snapshot = {
            "BACKUP_ENCRYPTION_KEY_PREVIOUS": prev_raw,
            "SIJARA_MASTER_KEY_PREVIOUS": _get_setting("SIJARA_MASTER_KEY_PREVIOUS", ""),
        }
        for idx, (kid, kval) in enumerate(
            resolve_previous_domain_keys(env_snapshot, "BACKUP_ENCRYPTION_KEY"), start=1
        ):
            target_id = kid or f"mprev{idx}"
            if target_id not in keys:
                keys[target_id] = _derive_aes256_key(kval)
    return keys


def encrypt_backup_bytes(
    plaintext: bytes,
    *,
    aad: bytes = b"",
    key_override: str | None = None,
    key_id_override: str | None = None,
) -> tuple[bytes, str, str]:
    """
    Encrypt raw backup archive bytes with AES-256-GCM (SIJARA_BKP_V1).
    Uses a fresh 96-bit os.urandom(12) nonce on every call.
    Returns (envelope_bytes, key_id, encrypted_sha256).
    """
    key_id, key = _get_active_backup_key_pair(
        key_override=key_override,
        key_id_override=key_id_override,
    )
    nonce = os.urandom(12)
    aesgcm = AESGCM(key)
    effective_aad = aad or f"SIJARA_BKP_V1:{key_id}".encode()
    ct = aesgcm.encrypt(nonce, plaintext, effective_aad)
    meta_line = f"{key_id}:{base64.b64encode(nonce).decode('ascii')}\n".encode("ascii")
    envelope = BACKUP_ENVELOPE_HEADER + meta_line + ct
    return envelope, key_id, sha256_hex(envelope)


def decrypt_backup_bytes(
    envelope: bytes,
    *,
    expected_encrypted_sha256: str = "",
    aad: bytes = b"",
    key_override: str | None = None,
    key_id_override: str | None = None,
    previous_keys_override: str | None = None,
) -> tuple[bytes, str]:
    """
    Verify outer SHA-256 (if provided), parse SIJARA_BKP_V1 envelope, and decrypt with AES-GCM tag verification.
    Returns (plaintext_bytes, key_id). Raises ValidationError on any tamper, corruption, or wrong key.
    """
    if expected_encrypted_sha256 and sha256_hex(envelope) != expected_encrypted_sha256:
        raise ValidationError(
            "Verifikasi SHA-256 berkas backup terenkripsi gagal (berkas rusak atau dimodifikasi)."
        )
    if not envelope.startswith(BACKUP_ENVELOPE_HEADER):
        raise ValidationError("Header amplop backup SIJARA_BKP_V1 tidak valid.")

    rest = envelope[len(BACKUP_ENVELOPE_HEADER):]
    nl_idx = rest.find(b"\n")
    if nl_idx == -1:
        raise ValidationError("Metadata header amplop backup SIJARA_BKP_V1 rusak.")
    meta_line = rest[:nl_idx].decode("ascii")
    ct = rest[nl_idx + 1:]

    if ":" not in meta_line:
        raise ValidationError("Format key_id:nonce amplop backup tidak valid.")
    key_id, nonce_b64 = meta_line.split(":", 1)
    try:
        nonce = base64.b64decode(nonce_b64.encode("ascii"))
    except Exception as exc:
        raise ValidationError(f"Nonce backup tidak valid: {exc}") from exc
    if len(nonce) != 12:
        raise ValidationError("Panjang nonce AES-GCM backup harus 12 byte.")

    keys = _get_all_backup_decryption_keys(
        key_override=key_override,
        key_id_override=key_id_override,
        previous_keys_override=previous_keys_override,
    )
    candidates = []
    if key_id in keys:
        candidates.append(keys[key_id])
    for kid, kbytes in keys.items():
        if kid != key_id:
            candidates.append(kbytes)

    effective_aad = aad or f"SIJARA_BKP_V1:{key_id}".encode()
    for kbytes in candidates:
        try:
            pt = AESGCM(kbytes).decrypt(nonce, ct, effective_aad)
            return pt, key_id
        except InvalidTag:
            continue

    raise ValidationError(
        "Dekripsi backup gagal: tag autentikasi AES-GCM tidak valid atau BACKUP_ENCRYPTION_KEY tidak cocok."
    )


def rotate_backup_envelope(
    envelope: bytes,
    *,
    expected_encrypted_sha256: str = "",
) -> tuple[bytes, str, str]:
    """Decrypt with previous/current backup key and re-encrypt under the active BACKUP_ENCRYPTION_KEY_ID."""
    plaintext, _ = decrypt_backup_bytes(envelope, expected_encrypted_sha256=expected_encrypted_sha256)
    return encrypt_backup_bytes(plaintext)



def _is_excluded_governance_relpath(rel_posix: str) -> bool:
    """Exclude healthz probe and any legacy deletion ledger/checkpoint files from backup/restore scope."""
    norm = rel_posix.lstrip("./")
    parts = Path(norm).parts
    if not parts:
        return True
    name = parts[-1]
    if name == ".healthz_probe":
        return True
    if parts[0] in {"governance", "governance_checkpoints"}:
        return True
    if name.startswith("deletion_ledger.jsonl") or name.startswith("deletion_ledger.checkpoint.json"):
        return True
    if name.endswith(".ledger.lock"):
        return True
    return False


def safe_extract_private_storage_tar(tar_path: Path, dest_dir: Path) -> int:
    """Safely extract private_storage.tar.gz into dest_dir, blocking traversal/links and excluding governance files."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    extracted = 0
    with tarfile.open(tar_path, mode="r:gz") as tf:
        for m in tf.getmembers():
            if m.issym() or m.islnk() or m.isdev():
                raise ValidationError(f"Tipe berkas tidak diizinkan dalam arsip private_storage: {m.name}")
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise ValidationError(f"Path tidak aman terdeteksi dalam arsip private_storage: {m.name}")
            if not m.isfile():
                continue
            if _is_excluded_governance_relpath(m.name):
                continue
            target = (dest_dir / m.name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise ValidationError(f"Path keluar dari direktori tujuan: {m.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            with src, target.open("wb") as out_fh:
                out_fh.write(src.read())
            extracted += 1
    return extracted


def _normalize_expected_archives(raw_entries: list[dict]) -> list[dict]:
    if not isinstance(raw_entries, list):
        raise ValidationError("Format archive inventory tidak valid: harus berupa daftar JSON.")
    normalized: list[dict] = []
    for idx, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            raise ValidationError(f"Entri archive inventory ke-{idx} bukan objek JSON.")
        rel = str(entry.get("stored_relative_path") or "").strip().lstrip("/")
        if not rel:
            continue
        normalized.append(
            {
                "archive_code": str(entry.get("archive_code") or "").strip(),
                "stored_relative_path": rel,
                "encrypted_sha256": str(entry.get("encrypted_sha256") or "").strip().lower(),
            }
        )
    return normalized


def _resolve_expected_archives(
    *,
    archive_inventory_path: Path | None = None,
    expected_archives: list[dict] | None = None,
) -> list[dict]:
    """
    P09-07: Resolve active ArchiveRecord expectations fail-closed.
    Never silently swallows DB or inventory read failures into an empty list.
    """
    if expected_archives is not None:
        return _normalize_expected_archives(expected_archives)

    if archive_inventory_path is not None:
        if not archive_inventory_path.exists():
            raise ValidationError(
                f"Backup diblokir (fail-closed): berkas archive inventory tidak ditemukan: {archive_inventory_path}"
            )
        try:
            parsed = json.loads(archive_inventory_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValidationError(
                f"Backup diblokir (fail-closed): berkas archive inventory JSON rusak: {exc}"
            ) from exc
        return _normalize_expected_archives(parsed)

    # Check active Django runtime or explicit DJANGO_SETTINGS_MODULE in CLI environment
    if django_settings is not None:
        configured = getattr(django_settings, "configured", False)
        if not configured and os.environ.get("DJANGO_SETTINGS_MODULE"):
            try:
                import django

                django.setup()
                configured = getattr(django_settings, "configured", False)
            except Exception as exc:
                raise ValidationError(
                    f"Backup diblokir (fail-closed): gagal menginisialisasi Django untuk memverifikasi ArchiveRecord: {exc}"
                ) from exc
        if configured:
            try:
                from apps.retention.models import ArchiveRecord

                rows = list(
                    ArchiveRecord.objects.exclude(stored_relative_path="").values(
                        "archive_code",
                        "stored_relative_path",
                        "encrypted_sha256",
                    )
                )
            except Exception as exc:
                raise ValidationError(
                    f"Backup diblokir (fail-closed): gagal membaca inventaris ArchiveRecord dari database: {exc}"
                ) from exc
            return _normalize_expected_archives(rows)

    return []


def create_encrypted_backup_package(
    *,
    db_dump_path: Path,
    private_storage_dir: Path,
    output_package_path: Path,
    output_manifest_path: Path,
    environment: str | None = None,
    archive_dir: Path | None = None,
    archive_inventory_path: Path | None = None,
    expected_archives: list[dict] | None = None,
) -> dict:
    """
    Package database.dump + private_storage.tar.gz (+ optional archives.tar.gz for ARCHIVE_ROOT)
    into an AES-256-GCM encrypted SIJARA_BKP_V1 file alongside a non-sensitive external JSON manifest
    (zero PII, zero clinical data, zero keys).
    """
    if not db_dump_path.exists() or db_dump_path.stat().st_size == 0:
        raise ValidationError(f"Berkas dump database tidak ditemukan atau kosong: {db_dump_path}")

    db_bytes = db_dump_path.read_bytes()
    db_sha = sha256_hex(db_bytes)

    expected_archive_entries = _resolve_expected_archives(
        archive_inventory_path=archive_inventory_path,
        expected_archives=expected_archives,
    )

    # Create deterministic tar.gz of PRIVATE_STORAGE_ROOT in memory (excluding probe/governance files)
    tar_buf = io.BytesIO()
    file_count = 0
    private_file_hashes: dict[str, str] = {}
    if private_storage_dir.exists():
        with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
            for item in sorted(private_storage_dir.rglob("*")):
                if item.is_file():
                    rel = item.relative_to(private_storage_dir).as_posix()
                    if _is_excluded_governance_relpath(rel):
                        continue
                    tf.add(item, arcname=rel)
                    private_file_hashes[rel] = sha256_file(item)
                    file_count += 1
    else:
        with tarfile.open(fileobj=tar_buf, mode="w:gz"):
            pass
    tar_bytes = tar_buf.getvalue()
    tar_sha = sha256_hex(tar_bytes)

    # Optional dedicated ARCHIVE_ROOT tar.gz (when archive_dir is provided)
    arc_tar_bytes: bytes | None = None
    arc_tar_sha = ""
    arc_file_count = 0
    archive_file_hashes: dict[str, str] = {}
    if archive_dir is not None:
        if expected_archive_entries and not archive_dir.exists():
            raise ValidationError(
                f"Backup diblokir (fail-closed): terdapat {len(expected_archive_entries)} entri ArchiveRecord aktif "
                f"tetapi direktori ARCHIVE_ROOT tidak ditemukan: {archive_dir}"
            )
        arc_buf = io.BytesIO()
        if archive_dir.exists():
            with tarfile.open(fileobj=arc_buf, mode="w:gz") as tf:
                for item in sorted(archive_dir.rglob("*")):
                    if item.is_file():
                        rel = item.relative_to(archive_dir).as_posix()
                        if _is_excluded_governance_relpath(rel):
                            continue
                        tf.add(item, arcname=rel)
                        archive_file_hashes[rel] = sha256_file(item)
                        arc_file_count += 1
        else:
            with tarfile.open(fileobj=arc_buf, mode="w:gz"):
                pass
        arc_tar_bytes = arc_buf.getvalue()
        arc_tar_sha = sha256_hex(arc_tar_bytes)

    # P09-07: Fail-closed cross-check of EVERY expected ArchiveRecord (existence + SHA-256)
    # regardless of whether --archive-dir was provided or omitted.
    if expected_archive_entries:
        missing_archives: list[str] = []
        corrupt_archives: list[str] = []
        for entry in expected_archive_entries:
            rel = entry["stored_relative_path"]
            exp_sha = entry["encrypted_sha256"]
            actual_sha = archive_file_hashes.get(rel)
            if actual_sha is None:
                # Legacy fallback: archive stored inside PRIVATE_STORAGE_ROOT
                actual_sha = private_file_hashes.get(rel)
            if actual_sha is None:
                missing_archives.append(rel)
                continue
            if exp_sha and actual_sha != exp_sha:
                corrupt_archives.append(rel)
        if missing_archives:
            raise ValidationError(
                f"Backup diblokir (fail-closed): {len(missing_archives)} berkas ArchiveRecord aktif "
                f"tidak ditemukan pada volume backup (ARCHIVE_ROOT={archive_dir or 'tidak diisi'}): "
                f"{', '.join(missing_archives[:5])}"
            )
        if corrupt_archives:
            raise ValidationError(
                f"Backup diblokir (fail-closed): {len(corrupt_archives)} berkas ArchiveRecord memiliki "
                f"checksum SHA-256 tidak cocok dengan database: {', '.join(corrupt_archives[:5])}"
            )

    inner_manifest = {
        "schema_version": BACKUP_SCHEMA_VERSION,
        "database_dump_sha256": db_sha,
        "database_dump_bytes": len(db_bytes),
        "private_storage_tar_sha256": tar_sha,
        "private_storage_file_count": file_count,
        "expected_archive_count": len(expected_archive_entries),
        "expected_archives": expected_archive_entries,
    }
    if arc_tar_bytes is not None:
        inner_manifest["archives_tar_sha256"] = arc_tar_sha
        inner_manifest["archives_file_count"] = arc_file_count

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.dump", db_bytes)
        zf.writestr("private_storage.tar.gz", tar_bytes)
        if arc_tar_bytes is not None:
            zf.writestr("archives.tar.gz", arc_tar_bytes)
        zf.writestr("inner_manifest.json", json.dumps(inner_manifest, sort_keys=True, indent=2).encode("utf-8"))

    plain_zip_bytes = zbuf.getvalue()
    plain_zip_sha = sha256_hex(plain_zip_bytes)

    envelope, key_id, enc_sha = encrypt_backup_bytes(plain_zip_bytes)

    output_package_path.parent.mkdir(parents=True, exist_ok=True)
    output_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    output_package_path.write_bytes(envelope)

    external_manifest = {
        "schema_version": BACKUP_SCHEMA_VERSION,
        "envelope_format": "SIJARA_BKP_V1",
        "cipher": "AES-256-GCM",
        "app_version": SIJARA_VERSION,
        "environment": (environment or _get_setting("SIJARA_ENVIRONMENT", "LOCAL")).upper(),
        "created_at_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "package_filename": output_package_path.name,
        "encryption_key_id": key_id,
        "encrypted_package_sha256": enc_sha,
        "encrypted_package_bytes": len(envelope),
        "plaintext_bundle_sha256": plain_zip_sha,
        "database_dump_sha256": db_sha,
        "private_storage_tar_sha256": tar_sha,
        "private_storage_file_count": file_count,
        "expected_archive_count": len(expected_archive_entries),
        "encryption_keys_excluded": True,
    }
    if arc_tar_bytes is not None:
        external_manifest["archives_tar_sha256"] = arc_tar_sha
        external_manifest["archives_file_count"] = arc_file_count
    output_manifest_path.write_text(json.dumps(external_manifest, indent=2, sort_keys=True), encoding="utf-8")
    return external_manifest


def decrypt_and_verify_backup_package(
    *,
    package_path: Path,
    manifest_path: Path,
    extract_dir: Path | None = None,
) -> dict:
    """
    Verify external manifest, outer SHA-256, AES-256-GCM tag, inner plaintext bundle SHA-256,
    and individual database.dump + private_storage.tar.gz (+ optional archives.tar.gz) SHA-256 checksums.
    If extract_dir is provided, extracts verified artifacts there.
    """
    if not package_path.exists():
        raise ValidationError(f"Berkas backup terenkripsi tidak ditemukan: {package_path}")
    if not manifest_path.exists():
        raise ValidationError(f"Manifest eksternal backup tidak ditemukan: {manifest_path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValidationError(f"Manifest backup JSON rusak: {exc}") from exc

    if manifest.get("envelope_format") != "SIJARA_BKP_V1":
        raise ValidationError("Format amplop pada manifest backup tidak dikenali.")

    envelope = package_path.read_bytes()
    expected_enc_sha = manifest.get("encrypted_package_sha256", "")
    if not expected_enc_sha:
        raise ValidationError("Manifest backup tidak memiliki encrypted_package_sha256.")

    plain_zip_bytes, key_id = decrypt_backup_bytes(
        envelope,
        expected_encrypted_sha256=expected_enc_sha,
    )

    expected_plain_sha = manifest.get("plaintext_bundle_sha256", "")
    if expected_plain_sha and sha256_hex(plain_zip_bytes) != expected_plain_sha:
        raise ValidationError("Checksum SHA-256 paket plaintext backup tidak cocok dengan manifest.")

    arc_tar_bytes: bytes | None = None
    try:
        with zipfile.ZipFile(io.BytesIO(plain_zip_bytes), "r") as zf:
            names = zf.namelist()
            if len(names) != len(set(names)):
                raise ValidationError("Paket backup mengandung anggota ZIP duplikat.")
            inner_manifest = json.loads(zf.read("inner_manifest.json").decode("utf-8"))
            db_bytes = zf.read("database.dump")
            tar_bytes = zf.read("private_storage.tar.gz")
            if "archives.tar.gz" in names:
                arc_tar_bytes = zf.read("archives.tar.gz")
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Struktur paket backup bagian dalam rusak: {exc}") from exc

    if sha256_hex(db_bytes) != inner_manifest.get("database_dump_sha256") or sha256_hex(db_bytes) != manifest.get("database_dump_sha256"):
        raise ValidationError("Checksum SHA-256 database.dump tidak cocok.")
    if sha256_hex(tar_bytes) != inner_manifest.get("private_storage_tar_sha256") or sha256_hex(tar_bytes) != manifest.get("private_storage_tar_sha256"):
        raise ValidationError("Checksum SHA-256 private_storage.tar.gz tidak cocok.")

    expected_arc_sha = inner_manifest.get("archives_tar_sha256") or manifest.get("archives_tar_sha256")
    if expected_arc_sha:
        if arc_tar_bytes is None:
            raise ValidationError("Paket backup tidak memuat archives.tar.gz yang tercatat pada manifest.")
        if sha256_hex(arc_tar_bytes) != inner_manifest.get("archives_tar_sha256") or sha256_hex(arc_tar_bytes) != manifest.get("archives_tar_sha256"):
            raise ValidationError("Checksum SHA-256 archives.tar.gz tidak cocok.")

    # Validate tar.gz readability, path safety (block path traversal & symlinks), and expected archives
    extracted_hashes: dict[str, dict[str, str]] = {"private_storage": {}, "archives": {}}
    expected_archives_list = inner_manifest.get("expected_archives") or []
    expected_relpaths = {
        str(e.get("stored_relative_path") or "").lstrip("/")
        for e in expected_archives_list
        if isinstance(e, dict)
    }
    for label, tb in (("private_storage", tar_bytes), ("archives", arc_tar_bytes)):
        if tb is None:
            continue
        with tarfile.open(fileobj=io.BytesIO(tb), mode="r:gz") as tf:
            for m in tf.getmembers():
                if m.issym() or m.islnk() or m.isdev():
                    raise ValidationError(f"Tipe berkas tidak diizinkan dalam arsip {label}: {m.name}")
                if m.name.startswith("/") or ".." in Path(m.name).parts:
                    raise ValidationError(f"Path tidak aman terdeteksi dalam arsip {label}: {m.name}")
                if m.isfile():
                    norm_name = m.name.lstrip("./")
                    if norm_name in expected_relpaths:
                        fh = tf.extractfile(m)
                        if fh is not None:
                            extracted_hashes[label][norm_name] = sha256_hex(fh.read())

    if expected_archives_list:
        for entry in expected_archives_list:
            rel = str(entry.get("stored_relative_path") or "").lstrip("/")
            exp_sha = str(entry.get("encrypted_sha256") or "").strip().lower()
            actual_sha = extracted_hashes["archives"].get(rel) or extracted_hashes["private_storage"].get(rel)
            if actual_sha is None:
                raise ValidationError(
                    f"Verifikasi backup gagal (fail-closed): berkas ArchiveRecord '{rel}' tidak ditemukan di dalam paket backup."
                )
            if exp_sha and actual_sha != exp_sha:
                raise ValidationError(
                    f"Verifikasi backup gagal (fail-closed): checksum SHA-256 berkas ArchiveRecord '{rel}' di dalam paket tidak cocok."
                )

    result = {
        "verified": True,
        "key_id": key_id,
        "environment": manifest.get("environment", ""),
        "database_dump_bytes": len(db_bytes),
        "private_storage_file_count": inner_manifest.get("private_storage_file_count", 0),
        "archives_file_count": inner_manifest.get("archives_file_count", 0),
        "expected_archive_count": inner_manifest.get("expected_archive_count", len(expected_archives_list)),
        "has_archives_tar": arc_tar_bytes is not None,
    }

    if extract_dir is not None:
        extract_dir.mkdir(parents=True, exist_ok=True)
        db_out = extract_dir / "database.dump"
        tar_out = extract_dir / "private_storage.tar.gz"
        db_out.write_bytes(db_bytes)
        tar_out.write_bytes(tar_bytes)
        result["database_dump_path"] = str(db_out)
        result["private_storage_tar_path"] = str(tar_out)
        if arc_tar_bytes is not None:
            arc_out = extract_dir / "archives.tar.gz"
            arc_out.write_bytes(arc_tar_bytes)
            result["archives_tar_path"] = str(arc_out)

    return result


def _cli() -> int:
    parser = argparse.ArgumentParser(description="SIJARA Encrypted Backup CLI (SIJARA_BKP_V1 / AES-256-GCM)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_enc = sub.add_parser("encrypt", help="Encrypt database.dump + private_storage (+ archives) into SIJARA_BKP_V1 package")
    p_enc.add_argument("--db-dump", required=True, type=Path)
    p_enc.add_argument("--private-dir", required=True, type=Path)
    p_enc.add_argument("--archive-dir", default=None, type=Path)
    p_enc.add_argument("--archive-inventory", default=None, type=Path)
    p_enc.add_argument("--out-package", required=True, type=Path)
    p_enc.add_argument("--out-manifest", required=True, type=Path)
    p_enc.add_argument("--environment", default=None)

    p_ver = sub.add_parser("verify", help="Verify encrypted backup package without writing plaintext files")
    p_ver.add_argument("--package", required=True, type=Path)
    p_ver.add_argument("--manifest", required=True, type=Path)

    p_dec = sub.add_parser("decrypt", help="Verify and extract encrypted backup package into a temp directory")
    p_dec.add_argument("--package", required=True, type=Path)
    p_dec.add_argument("--manifest", required=True, type=Path)
    p_dec.add_argument("--extract-dir", required=True, type=Path)

    p_ext = sub.add_parser("extract-private", help="Safely extract private_storage.tar.gz or archives.tar.gz")
    p_ext.add_argument("--tar", required=True, type=Path)
    p_ext.add_argument("--dest", required=True, type=Path)

    args = parser.parse_args()
    try:
        if args.cmd == "encrypt":
            res = create_encrypted_backup_package(
                db_dump_path=args.db_dump,
                private_storage_dir=args.private_dir,
                archive_dir=args.archive_dir,
                archive_inventory_path=args.archive_inventory,
                output_package_path=args.out_package,
                output_manifest_path=args.out_manifest,
                environment=args.environment,
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "verify":
            res = decrypt_and_verify_backup_package(
                package_path=args.package,
                manifest_path=args.manifest,
                extract_dir=None,
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "decrypt":
            res = decrypt_and_verify_backup_package(
                package_path=args.package,
                manifest_path=args.manifest,
                extract_dir=args.extract_dir,
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "extract-private":
            cnt = safe_extract_private_storage_tar(args.tar, args.dest)
            print(json.dumps({"extracted_files": cnt}, indent=2))
        return 0
    except Exception as exc:
        print(f"[BACKUP_CRYPTO ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
