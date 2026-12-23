import hashlib
import stat
import unicodedata
import zipfile
import zlib
from pathlib import PurePosixPath, PureWindowsPath

from django.core.exceptions import ValidationError


MAX_ARCHIVE_BYTES = 25 * 1024 * 1024
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 2000
MAX_COMPRESSION_RATIO = 1000
ALLOWED_ARCHIVE_MIME_TYPES = {
    "application/zip",
    "application/x-zip-compressed",
    "application/octet-stream",
}


def validate_and_hash_archive(uploaded_file):
    if uploaded_file.size > MAX_ARCHIVE_BYTES:
        raise ValidationError("The ZIP archive must not exceed 25 MiB.")
    if not uploaded_file.name.lower().endswith(".zip"):
        raise ValidationError("Upload a file with the .zip extension.")
    if uploaded_file.content_type not in ALLOWED_ARCHIVE_MIME_TYPES:
        raise ValidationError("The uploaded file must have a ZIP-compatible MIME type.")

    uploaded_file.seek(0)
    try:
        with zipfile.ZipFile(uploaded_file, "r") as archive:
            members = archive.infolist()
            if not members:
                raise ValidationError("The ZIP archive is empty.")
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise ValidationError(
                    f"The ZIP archive may contain at most {MAX_ARCHIVE_MEMBERS} entries."
                )

            total_expanded_bytes = 0
            seen_paths = set()
            files = []

            for member in members:
                raw_name = member.orig_filename
                normalized_name = raw_name.replace("\\", "/")
                if (
                    not normalized_name
                    or "\x00" in raw_name
                    or normalized_name.startswith("/")
                    or PureWindowsPath(normalized_name).drive
                ):
                    raise ValidationError("The ZIP archive contains an unsafe path.")

                parts = normalized_name.split("/")
                if any(part == ".." for part in parts):
                    raise ValidationError("The ZIP archive contains a path traversal entry.")
                if any(part == "" for part in parts[:-1]):
                    raise ValidationError("The ZIP archive contains an invalid path.")

                path = PurePosixPath(
                    "/".join(part for part in parts if part not in {"", "."})
                )
                if not path.parts:
                    raise ValidationError("The ZIP archive contains an invalid path.")

                mode = member.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValidationError("Symbolic links are not allowed in ZIP archives.")
                if member.flag_bits & 0x1:
                    raise ValidationError("Encrypted ZIP entries are not supported.")

                path_name = unicodedata.normalize("NFC", path.as_posix())
                path_key = path_name.casefold()
                if path_key in seen_paths:
                    raise ValidationError("The ZIP archive contains duplicate paths.")
                seen_paths.add(path_key)

                total_expanded_bytes += member.file_size
                if total_expanded_bytes > MAX_EXPANDED_BYTES:
                    raise ValidationError(
                        "The expanded ZIP archive must not exceed 100 MiB."
                    )
                if (
                    member.file_size
                    and member.file_size / max(member.compress_size, 1)
                    > MAX_COMPRESSION_RATIO
                ):
                    raise ValidationError(
                        "The ZIP archive contains an entry with an unsafe compression ratio."
                    )

                if not member.is_dir():
                    files.append((path_name, member))

            if not files:
                raise ValidationError("The ZIP archive must contain at least one file.")

            digest = hashlib.sha256()
            expanded_bytes_read = 0
            for path_name, member in sorted(files, key=lambda item: item[0]):
                encoded_path = path_name.encode("utf-8")
                digest.update(len(encoded_path).to_bytes(4, "big"))
                digest.update(encoded_path)
                digest.update(member.file_size.to_bytes(8, "big"))

                member_bytes_read = 0
                with archive.open(member, "r") as source:
                    while chunk := source.read(64 * 1024):
                        member_bytes_read += len(chunk)
                        expanded_bytes_read += len(chunk)
                        if expanded_bytes_read > MAX_EXPANDED_BYTES:
                            raise ValidationError(
                                "The expanded ZIP archive must not exceed 100 MiB."
                            )
                        digest.update(chunk)

                if member_bytes_read != member.file_size:
                    raise ValidationError("The ZIP archive contains a truncated entry.")

            return digest.hexdigest()
    except (
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
        ValueError,
        zlib.error,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
    ) as error:
        raise ValidationError("The uploaded file is not a valid, readable ZIP archive.") from error
    finally:
        uploaded_file.seek(0)
