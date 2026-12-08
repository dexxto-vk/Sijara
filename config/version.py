"""Single authoritative version and format metadata for SIJARA."""

SIJARA_VERSION = "1.0.0-rc.2"

# Separate format/schema versions so application upgrades NEVER break historical decryption or verification
DOC_ENVELOPE_FORMAT = "SIJARA_DOC_V1"
ARCHIVE_ENVELOPE_FORMAT = "SIJARA_ARC_V1"
BACKUP_ENVELOPE_FORMAT = "SIJARA_BKP_V1"
BACKUP_SCHEMA_VERSION = "1.1"
ARCHIVE_BUNDLE_SCHEMA_VERSION = "1.2"
