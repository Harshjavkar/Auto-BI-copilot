"""Dataset file upload, validation, and storage.

All uploaded data (file names, column names, cell values) is treated as
untrusted input. User-supplied input never becomes part of a storage path;
each upload lives under ``DATA_DIR/datasets/<uuid4>/`` with a server-generated
name (``source.csv`` or ``source.db``).
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass

from fastapi import UploadFile

from ..core.config import get_settings
from ..core.errors import UploadError

_ALLOWED_EXTENSIONS = {".csv", ".db", ".sqlite", ".sqlite3"}
_SQLITE_MAGIC = b"SQLite format 3\x00"
_CHUNK_SIZE = 1024 * 1024

_WINDOWS_RESERVED = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_BAD_IDENT_RE = re.compile(r"[^A-Za-z0-9_]+")


@dataclass
class StoredFile:
    dataset_id: str
    storage_dir: str
    stored_name: str
    size_bytes: int
    kind: str
    display_name: str


def sanitize_display_name(filename: str) -> str:
    """Sanitize a user-supplied filename for use as display metadata only."""
    if not filename:
        return "dataset"
    # Strip any directory components (both separators).
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    # Remove control characters.
    name = _CONTROL_CHARS_RE.sub("", name)
    name = name.lstrip(". ").strip()
    if not name:
        return "dataset"
    stem = name.rsplit(".", 1)[0] if "." in name else name
    if stem.upper() in _WINDOWS_RESERVED:
        stem = "dataset"
    # Truncate to a safe length.
    if len(stem) > 100:
        stem = stem[:100].rstrip(" .")
    # Re-attach extension if present.
    ext = ""
    if "." in name:
        ext = name[name.rindex(".") :]
    result = stem + ext
    return result or "dataset"


def extension_for_filename(filename: str) -> str:
    return os.path.splitext(filename)[1].lower()


def validate_extension(ext: str) -> None:
    if ext not in _ALLOWED_EXTENSIONS:
        raise UploadError(
            "unsupported_media_type",
            f"Unsupported file extension '{ext}'. Allowed: .csv, .db, .sqlite, .sqlite3",
            status_code=415,
        )


def kind_for_extension(ext: str) -> str:
    return "csv" if ext == ".csv" else "sqlite"


def sanitize_sql_identifier(name: str) -> str:
    ident = _BAD_IDENT_RE.sub("_", name).strip("_")
    if not ident or ident[0].isdigit():
        ident = "t_" + ident
    return ident[:64]


def _read_head(path: str, size: int = 16) -> bytes:
    with open(path, "rb") as f:
        return f.read(size)


def _is_sqlite_magic(head: bytes) -> bool:
    return head.startswith(_SQLITE_MAGIC)


def _decode_csv_bytes(raw: bytes) -> str:
    """Decode CSV bytes as text, trying UTF-8 (with BOM) then latin-1.

    Rejects binaries / NUL bytes. Returns UTF-8 encoded text (BOM stripped).
    """
    if b"\x00" in raw:
        raise UploadError(
            "invalid_content",
            "CSV file contains binary data (NUL bytes) and is not valid text.",
            status_code=422,
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("latin-1")
        except UnicodeDecodeError as exc:
            raise UploadError(
                "invalid_content",
                "CSV file is not decodable text.",
                status_code=422,
            ) from exc
    return text


async def store_upload(upload_file: UploadFile, settings=None) -> StoredFile:
    """Validate and persist an uploaded file, returning its storage record.

    The size cap is enforced while streaming to disk (the whole body is never
    read into memory at once). On any validation failure the partial file is
    removed and no registry row is created.
    """
    settings = settings or get_settings()
    filename = upload_file.filename or ""
    ext = extension_for_filename(filename)
    validate_extension(ext)
    kind = kind_for_extension(ext)

    dataset_id = str(uuid.uuid4())
    storage_dir = os.path.join(settings.DATA_DIR, "datasets", dataset_id)
    stored_name = "source.csv" if kind == "csv" else "source.db"
    dest_path = os.path.join(storage_dir, stored_name)
    os.makedirs(storage_dir, exist_ok=True)

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    total = 0
    too_large = False
    try:
        with open(dest_path, "wb") as out:
            while True:
                chunk = await upload_file.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    too_large = True
                    break
                out.write(chunk)
    except Exception as exc:  # pragma: no cover - defensive
        _remove_dir(storage_dir)
        raise UploadError(
            "upload_failed", "Failed to write uploaded file.", status_code=500
        ) from exc
    finally:
        await upload_file.close()

    # The file handle is closed before cleanup so removal works on Windows too.
    if too_large:
        _remove_dir(storage_dir)
        raise UploadError(
            "file_too_large",
            f"File exceeds {settings.MAX_UPLOAD_MB} MB limit.",
            status_code=413,
        )

    size_bytes = total
    display_name = sanitize_display_name(filename)

    # Content sniffing.
    head = _read_head(dest_path)
    if kind == "sqlite":
        if not _is_sqlite_magic(head):
            _remove_dir(storage_dir)
            raise UploadError(
                "invalid_content",
                "File does not appear to be a SQLite database.",
                status_code=422,
            )
    else:
        # CSV: read whole file (already size-capped) and validate as text.
        with open(dest_path, "rb") as f:
            raw = f.read()
        try:
            text = _decode_csv_bytes(raw)
        except UploadError:
            _remove_dir(storage_dir)
            raise
        if not text.strip():
            _remove_dir(storage_dir)
            raise UploadError(
                "invalid_content",
                "CSV file is empty.",
                status_code=422,
            )

    return StoredFile(
        dataset_id=dataset_id,
        storage_dir=storage_dir,
        stored_name=stored_name,
        size_bytes=size_bytes,
        kind=kind,
        display_name=display_name,
    )


def _remove_dir(path: str) -> None:
    import shutil

    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
