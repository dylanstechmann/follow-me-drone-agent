"""Pure-stdlib fail-closed I/O, limits, strict JSON, privacy guards, and atomic writes
for `follow_me.blackbox`.

SYNTHETIC / PRE-FLIGHT ONLY — NEVER FLIGHT-READY.
Zero dependency on `blackbox_core`, `blackbox_gate`, `blackbox`, or any network/hardware API.
Never emits global latitude/longitude keys (`lat`, `lon`, `latitude`, `longitude`,
`lat_deg`, `lon_deg`) or hardware/wall-clock privacy keys (`uid`, `uid2`, `time_unix_usec`).
"""

from __future__ import annotations

import errno
import json
import math
import os
import re
import secrets
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

INSPECT_SCHEMA: Final[str] = "follow-me-mavlink-inspect/1"
STRIP_SCHEMA: Final[str] = "follow-me-mavlink-strip/1"
AUDIT_DIFF_SCHEMA: Final[str] = "follow-me-safety-audit-diff/1"
ENVELOPE_SCHEMA: Final[str] = "follow-me-safety-envelope/1"
GATE_SCHEMA: Final[str] = "follow-me-blackbox-gate/1"
GATE_SUITE_SCHEMA: Final[str] = "follow-me-blackbox-gate-suite/1"

MAX_CAPTURE_BYTES: Final[int] = 32 * 1024 * 1024
MAX_AUDIT_BYTES: Final[int] = 16 * 1024 * 1024
MAX_SCHEDULE_BYTES: Final[int] = 8 * 1024 * 1024
MAX_ENVELOPE_BYTES: Final[int] = 1 * 1024 * 1024
MAX_GATE_SUITE_BYTES: Final[int] = 1 * 1024 * 1024
MAX_SIGNING_KEY_FILE_BYTES: Final[int] = 256
MAX_JSON_DEPTH: Final[int] = 256
MAX_POLYGON_VERTICES: Final[int] = 256
MAX_EXCLUSION_POLYGONS: Final[int] = 32
MAX_GATE_CASES: Final[int] = 32
MAX_STATUSTEXTS: Final[int] = 200
MAX_SCHEDULE_STEPS: Final[int] = 100_000
MIN_SAMPLE_HZ: Final[float] = 0.1
MAX_SAMPLE_HZ: Final[float] = 50.0
DEFAULT_SAMPLE_HZ: Final[float] = 2.0
DEFAULT_FLOAT_TOL: Final[float] = 1e-6
DEFAULT_MAX_DIVERGENCES: Final[int] = 25
MAX_DIVERGENCES_CAP: Final[int] = 10_000

_DEFAULT_MAX_RADIUS_M: Final[float] = 100.0
_DEFAULT_MIN_ALTITUDE_M: Final[float] = 1.5
_DEFAULT_MAX_ALTITUDE_M: Final[float] = 30.0
_DEFAULT_HOME_EAST_M: Final[float] = 0.0
_DEFAULT_HOME_NORTH_M: Final[float] = 0.0
_UNSET: Final[object] = object()
_MISSING: Final[object] = object()

FORBIDDEN_GEO_KEYS: Final[frozenset[str]] = frozenset(
    {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg"}
)
FORBIDDEN_PRIVACY_KEYS: Final[frozenset[str]] = frozenset(
    {"uid", "uid2", "time_unix_usec"}
)
_FORBIDDEN_PRIVACY_METADATA_KEYS: Final[frozenset[str]] = FORBIDDEN_PRIVACY_KEYS

_IGNORED_DIR_FSYNC_ERRNOS: Final[frozenset[int]] = frozenset(
    {
        errno.EINVAL,
        errno.EROFS,
        errno.EBADF,
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
        getattr(errno, "ENOTSUP", errno.EINVAL),
    }
)

_HEX_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_SUPPORTS_DIR_FD: Final[bool] = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in os.supports_dir_fd
    and os.mkdir in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
    and os.replace in os.supports_dir_fd
    and os.stat in os.supports_dir_fd
)

_GATE_CASE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")


class BlackboxError(ValueError):
    """Fail-closed validation, I/O, or privacy error raised by `follow_me.blackbox`."""


def _facade_attr(name: str, default: Any) -> Any:
    """Resolve a configurable constant or hook on `follow_me.blackbox` without circular imports."""
    facade = sys.modules.get("follow_me.blackbox")
    if facade is not None:
        val = getattr(facade, name, _MISSING)
        if val is not _MISSING:
            return val
    return default


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _check_int(
    value: object,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BlackboxError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise BlackboxError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise BlackboxError(f"{name} must be <= {maximum}")
    return value


def _check_finite_float(
    value: object,
    name: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BlackboxError(f"{name} must be a finite number")
    try:
        out = float(value)
    except OverflowError as exc:
        raise BlackboxError(f"{name} must be a finite number") from exc
    if not math.isfinite(out):
        raise BlackboxError(f"{name} must be a finite number")
    if minimum is not None and out < minimum:
        raise BlackboxError(f"{name} must be >= {minimum}")
    if maximum is not None and out > maximum:
        raise BlackboxError(f"{name} must be <= {maximum}")
    return _normalize_zero(out)


def _reject_json_constant(token: str) -> object:
    raise BlackboxError(f"non-standard JSON constant {token!r} is not allowed")


def _parse_finite_json_float(token: str) -> float:
    val = float(token)
    if not math.isfinite(val):
        raise BlackboxError(f"non-finite JSON float {token!r} is not allowed")
    return _normalize_zero(val)


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise BlackboxError(f"duplicate JSON key {key!r} is not allowed")
        out[key] = value
    return out


def _loads_strict_json(text: str, *, label: str) -> object:
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            parse_float=_parse_finite_json_float,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except BlackboxError:
        raise
    except RecursionError as exc:
        raise BlackboxError(f"{label} JSON nesting depth exceeds limit") from exc
    except (json.JSONDecodeError, ValueError) as exc:
        raise BlackboxError(f"invalid {label} JSON: {exc}") from exc


def _has_surrogates(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _check_no_symlink_components(path: Path, *, label: str, allow_dot: bool = False) -> None:
    raw = str(path)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")
    parts = path.parts
    if not parts:
        if allow_dot:
            if os.path.islink("."):
                raise BlackboxError(f"refusing symlink in {label} path")
            return
        raise BlackboxError(f"{label} path is empty")
    current = Path(parts[0])
    if os.path.islink(current):
        raise BlackboxError(f"refusing symlink in {label} path")
    for part in parts[1:]:
        current = current / part
        if os.path.islink(current):
            raise BlackboxError(f"refusing symlink in {label} path")


def _read_bounded_fd(fd: int, *, max_bytes: int, label: str) -> str:
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise BlackboxError(f"{label} must be a regular file")
        if st.st_size > max_bytes:
            raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")
        chunks: list[bytes] = []
        total = 0
        while True:
            remaining = (max_bytes + 1) - total
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")
        raw = b"".join(chunks)
    except OSError as exc:
        raise BlackboxError(
            f"cannot read {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BlackboxError(f"{label} is not valid UTF-8") from exc


def _read_bounded_text(path: Path | str, *, max_bytes: int, label: str) -> str:
    p = Path(path)
    _check_no_symlink_components(p, label=label)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(p, flags)
    except OSError as exc:
        raise BlackboxError(
            f"cannot open {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    return _read_bounded_fd(fd, max_bytes=max_bytes, label=label)


def _read_bounded_text_in_dir_fd(
    dir_fd: int, name: str, *, max_bytes: int, label: str
) -> str:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BlackboxError(f"refusing symlink for {label}") from exc
        raise BlackboxError(
            f"cannot open {label}: {exc.strerror or type(exc).__name__}"
        ) from exc
    return _read_bounded_fd(fd, max_bytes=max_bytes, label=label)


def validate_output_destination(path: Path | str, *, label: str) -> Path:
    """Validate that `path` is a safe non-symlink regular-file destination without mutating disk."""
    raw = str(path)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")
    raw_leaf = raw.rsplit("/", 1)[-1]
    if os.sep != "/":
        raw_leaf = raw_leaf.rsplit(os.sep, 1)[-1]
    if raw_leaf in ("", ".", ".."):
        raise BlackboxError(f"{label} destination must be a regular file, not a directory path")
    p = Path(raw)
    parts = p.parts
    if not parts:
        raise BlackboxError(f"{label} destination must be a regular file")
    prefix: Path | None = None
    for part in parts:
        if part == "..":
            if prefix is not None and not os.path.isdir(prefix):
                raise BlackboxError(
                    f"{label} path contains '..' after a non-directory component"
                )
            prefix = Path(part) if prefix is None else prefix / part
        else:
            prefix = Path(part) if prefix is None else prefix / part
        if os.path.islink(prefix):
            raise BlackboxError(f"refusing symlink in {label} path")

    norm = Path(os.path.normpath(raw))
    if norm.name in ("", ".", ".."):
        raise BlackboxError(f"{label} destination must be a regular file")
    norm_prefix: Path | None = None
    for part in norm.parts:
        norm_prefix = Path(part) if norm_prefix is None else norm_prefix / part
        if os.path.islink(norm_prefix):
            raise BlackboxError(f"refusing symlink in {label} path")
    try:
        st = os.lstat(norm)
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label} destination: {exc.strerror or type(exc).__name__}"
        ) from exc
    if st is not None and (stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode)):
        raise BlackboxError(f"{label} destination must be a regular file")
    _check_no_symlink_components(norm.parent, label=f"{label} parent", allow_dot=True)
    return norm


_validate_output_destination = validate_output_destination


def check_distinct_output_paths(
    path_a: Path | str,
    path_b: Path | str,
    *,
    label_a: str = "first",
    label_b: str = "second",
) -> None:
    """Reject two output paths that normalize or hardlink to the same file."""
    abs_a = os.path.abspath(os.path.normpath(str(path_a)))
    abs_b = os.path.abspath(os.path.normpath(str(path_b)))
    if abs_a == abs_b:
        raise BlackboxError(f"{label_a} and {label_b} must point to different files")
    if os.path.exists(abs_a) and os.path.exists(abs_b) and os.path.samefile(abs_a, abs_b):
        raise BlackboxError(f"{label_a} and {label_b} must point to different files")


def _bounded_temp_prefix(filename: str, *, max_utf8_bytes: int = 128) -> str:
    encoded = filename.encode("utf-8")
    if len(encoded) > max_utf8_bytes:
        stem = encoded[:max_utf8_bytes].decode("utf-8", errors="ignore")
    else:
        stem = filename
    safe = stem or "tmp"
    return f".{safe}."


def _open_existing_dir_fd(norm: Path, *, label: str) -> tuple[int, os.stat_result]:
    """Read-only sibling of `_open_or_create_dir_fd`: open existing `norm` with `O_DIRECTORY | O_NOFOLLOW`."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = norm.parts
    if not parts or parts == (".",):
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise BlackboxError(f"refusing symlink in {label} directory") from exc
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts: tuple[str, ...] = ()
    elif norm.is_absolute() and parts[0].startswith(os.sep):
        try:
            cur_fd = os.open(parts[0], os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts[1:]
    else:
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot open {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts

    try:
        for part in walk_parts:
            if part in ("", "."):
                continue
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise BlackboxError(f"refusing symlink in {label} directory") from exc
                if exc.errno == errno.ENOTDIR:
                    raise BlackboxError(f"{label} must be a directory") from exc
                raise BlackboxError(
                    f"cannot open {label}: {exc.strerror or type(exc).__name__}"
                ) from exc
            old_fd = cur_fd
            cur_fd = next_fd
            os.close(old_fd)

        try:
            dir_st = os.fstat(cur_fd)
            if not stat.S_ISDIR(dir_st.st_mode):
                raise BlackboxError(f"{label} must be a directory")
            lstat_st = os.lstat(norm)
            if (
                stat.S_ISLNK(lstat_st.st_mode)
                or not stat.S_ISDIR(lstat_st.st_mode)
                or not os.path.samestat(dir_st, lstat_st)
            ):
                raise BlackboxError(f"{label} changed or is not a real directory")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
    except BaseException:
        os.close(cur_fd)
        raise
    return cur_fd, dir_st


def _validate_existing_dir_path(raw_dir: Path | str, *, label: str) -> Path:
    """Validate an existing directory path via dual raw and normalized ancestor `os.lstat` checks."""
    if not isinstance(raw_dir, (str, Path)):
        raise BlackboxError(f"{label} path must be a str or Path")
    raw = str(raw_dir)
    if not raw or "\x00" in raw or _has_surrogates(raw):
        raise BlackboxError(f"{label} path must be a non-empty valid UTF-8 NUL-free path")

    p = Path(raw)
    if not p.parts:
        try:
            dot_st = os.lstat(".")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(dot_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
        if not stat.S_ISDIR(dot_st.st_mode):
            raise BlackboxError(f"{label} must be a directory")
    else:
        prefix: Path | None = None
        for part in p.parts:
            if part == "..":
                if prefix is not None and not os.path.isdir(prefix):
                    raise BlackboxError(
                        f"{label} path contains '..' after a non-directory component"
                    )
                prefix = Path(part) if prefix is None else prefix / part
            else:
                prefix = Path(part) if prefix is None else prefix / part
            try:
                st = os.lstat(prefix)
            except OSError as exc:
                raise BlackboxError(
                    f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
                ) from exc
            if stat.S_ISLNK(st.st_mode):
                raise BlackboxError(f"refusing symlink in {label} path")

    norm = Path(os.path.normpath(raw))
    if not norm.parts:
        try:
            leaf_st = os.lstat(".")
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(leaf_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
        if not stat.S_ISDIR(leaf_st.st_mode):
            raise BlackboxError(f"{label} must be a directory")
        return Path(".")

    norm_prefix: Path | None = None
    leaf_st: os.stat_result | None = None
    for part in norm.parts:
        norm_prefix = Path(part) if norm_prefix is None else norm_prefix / part
        try:
            leaf_st = os.lstat(norm_prefix)
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(leaf_st.st_mode):
            raise BlackboxError(f"refusing symlink in {label} path")
    assert leaf_st is not None
    if not stat.S_ISDIR(leaf_st.st_mode):
        raise BlackboxError(f"{label} must be a directory")
    return norm


def _scan_strict_json_entries(
    norm_dir: Path, *, dir_fd: int | None, label: str
) -> list[tuple[str, str]]:
    """Fail-closed scan requiring 1..MAX_GATE_CASES regular lowercase `.json` files with valid stems."""
    max_cases = _facade_attr("MAX_GATE_CASES", MAX_GATE_CASES)
    raw_names: list[str] = []
    try:
        target: int | Path = dir_fd if dir_fd is not None else norm_dir
        with os.scandir(target) as it:
            for entry in it:
                raw_names.append(entry.name)
                if len(raw_names) > max_cases:
                    raise BlackboxError(
                        f"{label} exceeds maximum of {max_cases} entries"
                    )
    except BlackboxError:
        raise
    except OSError as exc:
        raise BlackboxError(
            f"cannot scan {label}: {exc.strerror or type(exc).__name__}"
        ) from exc

    if not raw_names:
        raise BlackboxError(f"{label} contains no .json files")

    raw_names.sort()
    discovered: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for name in raw_names:
        if not name or "\x00" in name or _has_surrogates(name):
            raise BlackboxError(f"{label} contains an invalid non-UTF-8 filename")
        try:
            if dir_fd is not None:
                st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            else:
                st = os.lstat(norm_dir / name)
        except OSError as exc:
            raise BlackboxError(
                f"cannot inspect entry in {label}: {exc.strerror or type(exc).__name__}"
            ) from exc
        if stat.S_ISLNK(st.st_mode):
            raise BlackboxError(f"refusing symlink entry in {label}")
        if stat.S_ISDIR(st.st_mode):
            raise BlackboxError(f"refusing subdirectory in {label}")
        if not stat.S_ISREG(st.st_mode):
            raise BlackboxError(f"refusing non-regular entry in {label}")
        if name.startswith("."):
            raise BlackboxError(
                f"refusing hidden file {_escape_path_segment(name)!r} in {label}"
            )
        if not name.endswith(".json"):
            raise BlackboxError(
                f"refusing non-.json file {_escape_path_segment(name)!r} in {label}"
            )
        case_id = name[:-5]
        if (
            not case_id
            or case_id in (".", "..")
            or case_id.startswith(".")
            or not _GATE_CASE_ID_RE.fullmatch(case_id)
        ):
            raise BlackboxError(
                f"invalid case id stem {_escape_path_segment(case_id)!r} in {label} "
                "(must match ^[A-Za-z0-9._-]{1,64}$ excluding '.' and '..')"
            )
        folded_id = case_id.casefold()
        if folded_id in seen_ids:
            raise BlackboxError(
                f"duplicate or case-colliding case id {case_id!r} in {label}"
            )
        seen_ids.add(folded_id)
        discovered.append((case_id, name))
    return discovered


def _check_output_not_in_dir(
    output_norm: Path,
    dir_norm: Path,
    dir_st: os.stat_result | None,
    *,
    output_label: str,
    dir_label: str,
) -> None:
    """Reject `--output` equal to or anywhere inside `dir_norm` via both lexical and inode checks."""
    out_abs = os.path.abspath(os.path.normpath(str(output_norm)))
    dir_abs = os.path.abspath(os.path.normpath(str(dir_norm)))
    dir_prefix = dir_abs if dir_abs.endswith(os.sep) else dir_abs + os.sep
    if out_abs == dir_abs or out_abs.startswith(dir_prefix):
        raise BlackboxError(f"{output_label} must not be inside {dir_label}")
    if dir_st is not None:
        anc = Path(out_abs).parent
        visited: set[Path] = set()
        while anc not in visited:
            visited.add(anc)
            try:
                anc_st = os.lstat(anc)
            except OSError:
                anc_st = None
            if anc_st is not None and os.path.samestat(anc_st, dir_st):
                raise BlackboxError(f"{output_label} must not be inside {dir_label}")
            if anc.parent == anc:
                break
            anc = anc.parent


def _open_or_create_dir_fd(parent: Path, *, label: str) -> int:
    """Walk/create `parent` step-by-step using `O_DIRECTORY | O_NOFOLLOW` + `dir_fd`."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = parent.parts
    if not parts or parts == (".",):
        try:
            return os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc

    if parts[0] == os.sep:
        try:
            cur_fd = os.open(os.sep, os.O_RDONLY | os.O_DIRECTORY)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts[1:]
    else:
        try:
            cur_fd = os.open(".", dir_flags)
        except OSError as exc:
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        walk_parts = parts

    for part in walk_parts:
        if part in ("", "."):
            continue
        try:
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if part == "..":
                    raise
                try:
                    os.mkdir(part, 0o777, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
        except OSError as exc:
            os.close(cur_fd)
            if exc.errno == errno.ELOOP:
                raise BlackboxError(f"refusing symlink in {label} directory") from exc
            raise BlackboxError(
                f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
            ) from exc
        os.close(cur_fd)
        cur_fd = next_fd
    return cur_fd


def _verify_regular_or_missing_in_dir_fd(dir_fd: int, name: str, *, label: str) -> None:
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise BlackboxError(
            f"cannot inspect {label} destination: {exc.strerror or type(exc).__name__}"
        ) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise BlackboxError(f"{label} destination must be a regular file")


@dataclass
class _StagedPosixWrite:
    dir_fd: int
    tmp_name: str
    dst_name: str
    label: str
    committed: bool = False


@dataclass
class _StagedFallbackWrite:
    tmp_path: Path
    dst_path: Path
    label: str
    committed: bool = False


def atomic_write_pairs(items: Sequence[tuple[Path | str, str, str]]) -> None:
    """Validate and stage all `(path, text, label)` items before committing atomic replaces.

    On POSIX systems supporting `dir_fd`, opens/creates parent directories step-by-step with
    `O_DIRECTORY | O_NOFOLLOW`, creates `0o600` temp files with `O_CREAT | O_EXCL | O_NOFOLLOW`,
    writes UTF-8 with `newline="\\n"` + `os.fsync()`, and commits with `os.replace(..., src_dir_fd,
    dst_dir_fd)` only after every item is staged.
    """
    if not items:
        return
    validated: list[tuple[Path, str, str]] = [
        (validate_output_destination(path, label=label), text, label)
        for path, text, label in items
    ]
    for i in range(len(validated)):
        for j in range(i + 1, len(validated)):
            check_distinct_output_paths(
                validated[i][0],
                validated[j][0],
                label_a=validated[i][2],
                label_b=validated[j][2],
            )

    if _facade_attr("_SUPPORTS_DIR_FD", _SUPPORTS_DIR_FD):
        staged_posix: list[_StagedPosixWrite] = []
        try:
            for norm, text, label in validated:
                dir_fd = _open_or_create_dir_fd(norm.parent, label=label)
                tmp_name: str | None = None
                tmp_fd: int | None = None
                try:
                    _verify_regular_or_missing_in_dir_fd(dir_fd, norm.name, label=label)
                    prefix = _bounded_temp_prefix(norm.name)
                    open_flags = (
                        os.O_WRONLY
                        | os.O_CREAT
                        | os.O_EXCL
                        | os.O_NOFOLLOW
                        | getattr(os, "O_BINARY", 0)
                    )
                    for _ in range(32):
                        candidate = f"{prefix}{secrets.token_hex(8)}.tmp"
                        try:
                            tmp_fd = os.open(candidate, open_flags, 0o600, dir_fd=dir_fd)
                            tmp_name = candidate
                            break
                        except FileExistsError:
                            continue
                    if tmp_fd is None or tmp_name is None:
                        raise BlackboxError(f"cannot allocate temporary file for {label}")
                    fd_to_wrap = tmp_fd
                    tmp_fd = None
                    with os.fdopen(fd_to_wrap, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write(text)
                        handle.flush()
                        os.fsync(handle.fileno())
                except BaseException:
                    if tmp_fd is not None:
                        try:
                            os.close(tmp_fd)
                        except OSError:
                            pass
                    if tmp_name is not None:
                        try:
                            os.unlink(tmp_name, dir_fd=dir_fd)
                        except OSError:
                            pass
                    try:
                        os.close(dir_fd)
                    except OSError:
                        pass
                    raise
                staged_posix.append(
                    _StagedPosixWrite(
                        dir_fd=dir_fd,
                        tmp_name=tmp_name,
                        dst_name=norm.name,
                        label=label,
                    )
                )

            for entry in staged_posix:
                _verify_regular_or_missing_in_dir_fd(
                    entry.dir_fd, entry.dst_name, label=entry.label
                )
                os.replace(
                    entry.tmp_name,
                    entry.dst_name,
                    src_dir_fd=entry.dir_fd,
                    dst_dir_fd=entry.dir_fd,
                )
                entry.committed = True
                try:
                    os.fsync(entry.dir_fd)
                except OSError as exc:
                    if exc.errno not in _IGNORED_DIR_FSYNC_ERRNOS:
                        raise
        except BlackboxError:
            raise
        except OSError as exc:
            raise BlackboxError(
                f"cannot write output file: {exc.strerror or type(exc).__name__}"
            ) from exc
        finally:
            for entry in staged_posix:
                if not entry.committed:
                    try:
                        os.unlink(entry.tmp_name, dir_fd=entry.dir_fd)
                    except OSError:
                        pass
                try:
                    os.close(entry.dir_fd)
                except OSError:
                    pass
        return

    # Non-POSIX fallback (still stages every temp file before committing replaces).
    staged_fb: list[_StagedFallbackWrite] = []
    try:
        for norm, text, label in validated:
            parent = norm.parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
                parent_st = os.lstat(parent)
            except OSError as exc:
                raise BlackboxError(
                    f"cannot prepare {label} directory: {exc.strerror or type(exc).__name__}"
                ) from exc
            if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
                raise BlackboxError(f"{label} parent must be a real directory")
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=parent,
                prefix=_bounded_temp_prefix(norm.name),
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            staged_fb.append(_StagedFallbackWrite(tmp_path=tmp_path, dst_path=norm, label=label))

        for entry in staged_fb:
            _check_no_symlink_components(entry.dst_path, label=entry.label)
            try:
                st_after = os.lstat(entry.dst_path)
            except FileNotFoundError:
                st_after = None
            if st_after is not None and (
                stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode)
            ):
                raise BlackboxError(f"{entry.label} destination must be a regular file")
            os.replace(entry.tmp_path, entry.dst_path)
            entry.committed = True
    except BlackboxError:
        raise
    except OSError as exc:
        raise BlackboxError(
            f"cannot write output file: {exc.strerror or type(exc).__name__}"
        ) from exc
    finally:
        for entry in staged_fb:
            if not entry.committed:
                try:
                    entry.tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass


def atomic_write_text(path: Path | str, text: str, *, label: str) -> None:
    """Atomically write UTF-8 text (`newline='\\n'`) to a validated non-symlink regular file."""
    atomic_write_pairs(((path, text, label),))


_atomic_write_text = atomic_write_text


def _escape_path_segment(seg: object) -> str:
    text = str(seg)
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or not ch.isprintable():
            if code <= 0xFF:
                out.append(f"\\x{code:02x}")
            elif code <= 0xFFFF:
                out.append(f"\\u{code:04x}")
            else:
                out.append(f"\\U{code:08x}")
        else:
            out.append(ch)
    return "".join(out)


def _format_geo_path(node: tuple[Any, str, object] | None) -> str:
    """Lazily materialize a control-escaped dotted/indexed path from an O(1) parent chain."""
    parts: list[str] = []
    cur = node
    while cur is not None:
        parent, sep, seg = cur
        escaped = _escape_path_segment(seg)
        if sep == "[":
            parts.append(f"[{escaped}]")
        elif sep:
            parts.append(f"{sep}{escaped}")
        else:
            parts.append(escaped)
        cur = parent
    parts.reverse()
    return "".join(parts)


def _assert_no_forbidden_keys(
    payload: object,
    forbidden_keys: frozenset[str],
    *,
    kind_label: str,
    _path: str = "root",
) -> None:
    """Iteratively enforce zero forbidden keys and bounded depth before emitting JSON."""
    if not isinstance(payload, (Mapping, list, tuple)):
        return
    max_depth = _facade_attr("MAX_JSON_DEPTH", MAX_JSON_DEPTH)
    stack: list[tuple[object, tuple[Any, str, object], int]] = [
        (payload, (None, "", _path), 0)
    ]
    while stack:
        current, node, depth = stack.pop()
        if depth > max_depth:
            raise BlackboxError("JSON nesting depth exceeds limit")
        if isinstance(current, Mapping):
            child_depth = depth + 1
            for key, value in current.items():
                if isinstance(key, str) and key.lower() in forbidden_keys:
                    full_path = _format_geo_path((node, ".", key))
                    raise BlackboxError(
                        f"forbidden {kind_label} key {_escape_path_segment(key)!r} detected at {full_path}"
                    )
                if child_depth > max_depth:
                    raise BlackboxError("JSON nesting depth exceeds limit")
                if isinstance(value, (Mapping, list, tuple)):
                    stack.append((value, (node, ".", key), child_depth))
        elif isinstance(current, (list, tuple)):
            child_depth = depth + 1
            for idx, item in enumerate(current):
                if child_depth > max_depth:
                    raise BlackboxError("JSON nesting depth exceeds limit")
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, (node, "[", idx), child_depth))


def assert_no_forbidden_geo_keys(payload: object, _path: str = "root") -> None:
    """Iteratively enforce zero forbidden geographic keys and bounded depth before emitting JSON."""
    _assert_no_forbidden_keys(
        payload, FORBIDDEN_GEO_KEYS, kind_label="geographic", _path=_path
    )


def assert_no_forbidden_privacy_keys(payload: object, _path: str = "root") -> None:
    """Iteratively enforce zero forbidden hardware/wall-clock privacy keys before emitting JSON."""
    _assert_no_forbidden_keys(
        payload,
        FORBIDDEN_PRIVACY_KEYS,
        kind_label="privacy",
        _path=_path,
    )


_assert_no_forbidden_privacy_keys = assert_no_forbidden_privacy_keys
_assert_no_forbidden_geo_keys = assert_no_forbidden_geo_keys


def _strip_forbidden_geo_keys(payload: object) -> tuple[object, int]:
    """Iteratively remove forbidden geo and hardware/wall-clock privacy keys from capture metadata.

    Returns `(cleaned, removed_geo_count)` so `redacted_metadata_geo_keys` retains its exact
    geographic-key count semantics while `uid`/`uid2`/`time_unix_usec` are also scrubbed.
    """
    max_depth = _facade_attr("MAX_JSON_DEPTH", MAX_JSON_DEPTH)
    removed = 0
    root_holder: list[object] = [None]
    stack: list[tuple[Any, Any, object, int]] = [(root_holder, 0, payload, 0)]
    while stack:
        container, slot, value, depth = stack.pop()
        if depth > max_depth:
            raise BlackboxError("JSON nesting depth exceeds limit")
        if isinstance(value, Mapping):
            new_dict: dict[str, object] = {}
            container[slot] = new_dict
            kept: list[tuple[str, object]] = []
            for key, sub_val in value.items():
                if isinstance(key, str):
                    low = key.lower()
                    if low in FORBIDDEN_GEO_KEYS:
                        removed += 1
                        continue
                    if low in FORBIDDEN_PRIVACY_KEYS:
                        continue
                k_str = str(key)
                new_dict[k_str] = None
                kept.append((k_str, sub_val))
            for k_str, sub_val in reversed(kept):
                stack.append((new_dict, k_str, sub_val, depth + 1))
        elif isinstance(value, list):
            new_list: list[object] = [None] * len(value)
            container[slot] = new_list
            for idx in range(len(value) - 1, -1, -1):
                stack.append((new_list, idx, value[idx], depth + 1))
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise BlackboxError("non-finite float in JSON payload")
            container[slot] = _normalize_zero(value)
        else:
            container[slot] = value
    return root_holder[0], removed


def _dumps_strict_json(payload: object) -> str:
    assert_no_forbidden_geo_keys(payload)
    assert_no_forbidden_privacy_keys(payload)
    try:
        return json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc


def _dumps_bounded_json(payload: object, *, max_bytes: int, label: str) -> str:
    """Serialize strict geo/privacy-free JSON within `max_bytes`, falling back to compact JSON."""
    assert_no_forbidden_geo_keys(payload)
    assert_no_forbidden_privacy_keys(payload)
    try:
        pretty = json.dumps(payload, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc
    if len(pretty.encode("utf-8")) <= max_bytes:
        return pretty
    try:
        compact = (
            json.dumps(payload, allow_nan=False, separators=(",", ":"), sort_keys=True) + "\n"
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise BlackboxError(f"failed strict JSON serialization: {exc}") from exc
    if len(compact.encode("utf-8")) <= max_bytes:
        return compact
    raise BlackboxError(f"{label} exceeds maximum size of {max_bytes} bytes")


def _resolve_signing_key_hex(
    signing_key_hex: str | None,
    signing_key_file: Path | str | None,
) -> str | None:
    if signing_key_hex is not None and signing_key_file is not None:
        raise BlackboxError("--signing-key-hex and --signing-key-file are mutually exclusive")
    if signing_key_file is not None:
        return _read_bounded_text(
            signing_key_file,
            max_bytes=_facade_attr("MAX_SIGNING_KEY_FILE_BYTES", MAX_SIGNING_KEY_FILE_BYTES),
            label="signing key file",
        ).strip()
    return signing_key_hex
