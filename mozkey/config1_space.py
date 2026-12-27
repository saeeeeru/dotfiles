#!/usr/bin/env python3
"""Set Mozkey/Mozc Space input to half-width in config1.db.

config1.db is a binary protobuf of mozc.config.Config. This script edits
the wire format directly so other stored fields stay intact. Standard
library only.

Verified against koyasi777/mozkey v1.4.0 src/protocol/config.proto:
  optional FundamentalCharacterForm space_character_form = 47
  FUNDAMENTAL_HALF_WIDTH = 2
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

SPACE_CHARACTER_FORM_FIELD = 47
FUNDAMENTAL_HALF_WIDTH = 2
WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_LEN = 2
WIRE_START_GROUP = 3
WIRE_END_GROUP = 4
WIRE_32BIT = 5

DEFAULT_CONFIG_PATH = (
    Path.home() / "Library" / "Application Support" / "Mozc" / "config1.db"
)


class ConfigDbError(ValueError):
    """Raised when config1.db cannot be parsed as a protobuf message."""


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ConfigDbError(f"negative varint: {value}")
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def decode_varint(data: bytes, index: int) -> tuple[int, int]:
    shift = 0
    result = 0
    while True:
        if index >= len(data):
            raise ConfigDbError("truncated varint")
        byte = data[index]
        index += 1
        result |= (byte & 0x7F) << shift
        if byte & 0x80 == 0:
            return result, index
        shift += 7
        if shift > 63:
            raise ConfigDbError("varint too long")


def encode_space_character_form(value: int = FUNDAMENTAL_HALF_WIDTH) -> bytes:
    tag = (SPACE_CHARACTER_FORM_FIELD << 3) | WIRE_VARINT
    return encode_varint(tag) + encode_varint(value)


def _skip_field(data: bytes, index: int, wire_type: int) -> int:
    if wire_type == WIRE_VARINT:
        _, index = decode_varint(data, index)
        return index
    if wire_type == WIRE_64BIT:
        end = index + 8
        if end > len(data):
            raise ConfigDbError("truncated 64-bit field")
        return end
    if wire_type == WIRE_LEN:
        length, index = decode_varint(data, index)
        end = index + length
        if end > len(data):
            raise ConfigDbError("truncated length-delimited field")
        return end
    if wire_type == WIRE_32BIT:
        end = index + 4
        if end > len(data):
            raise ConfigDbError("truncated 32-bit field")
        return end
    if wire_type == WIRE_START_GROUP:
        while True:
            if index >= len(data):
                raise ConfigDbError("truncated group field")
            tag, index = decode_varint(data, index)
            nested_wire = tag & 0x07
            if nested_wire == WIRE_END_GROUP:
                return index
            index = _skip_field(data, index, nested_wire)
    if wire_type == WIRE_END_GROUP:
        raise ConfigDbError("unexpected end-group tag")
    raise ConfigDbError(f"unsupported wire type: {wire_type}")


def iter_fields(data: bytes) -> list[tuple[int, int, bytes, int | None]]:
    """Return (field_number, wire_type, raw_bytes, varint_value_or_None)."""
    fields: list[tuple[int, int, bytes, int | None]] = []
    index = 0
    while index < len(data):
        start = index
        tag, index = decode_varint(data, index)
        field_number = tag >> 3
        wire_type = tag & 0x07
        if field_number == 0:
            raise ConfigDbError("invalid field number 0")
        value: int | None = None
        if wire_type == WIRE_VARINT:
            value, index = decode_varint(data, index)
        else:
            index = _skip_field(data, index, wire_type)
        fields.append((field_number, wire_type, data[start:index], value))
    return fields


def space_character_form_values(data: bytes) -> list[int]:
    values: list[int] = []
    for field_number, wire_type, _raw, value in iter_fields(data):
        if field_number != SPACE_CHARACTER_FORM_FIELD:
            continue
        if wire_type != WIRE_VARINT or value is None:
            raise ConfigDbError("space_character_form is not a varint")
        values.append(value)
    return values


def set_halfwidth_space(data: bytes) -> bytes:
    """Return config bytes with space_character_form = FUNDAMENTAL_HALF_WIDTH.

    Other fields keep their original encoding and order. Existing
    space_character_form entries are replaced with a single field.
    """
    fields = iter_fields(data)
    current = [
        value
        for field_number, wire_type, _raw, value in fields
        if field_number == SPACE_CHARACTER_FORM_FIELD
    ]
    if current == [FUNDAMENTAL_HALF_WIDTH]:
        return data

    out = bytearray()
    for field_number, _wire_type, raw, _value in fields:
        if field_number == SPACE_CHARACTER_FORM_FIELD:
            continue
        out.extend(raw)
    out.extend(encode_space_character_form())
    return bytes(out)


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config1.db.", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            os.chmod(tmp_path, path.stat().st_mode & 0o777)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def apply_halfwidth_space(path: Path) -> bool:
    """Write half-width Space into path. Return True if the file changed."""
    if path.exists():
        original = path.read_bytes()
        try:
            updated = set_halfwidth_space(original)
        except ConfigDbError as error:
            raise ConfigDbError(f"{path}: {error}") from error
        if updated == original:
            return False
        atomic_write(path, updated)
        return True

    atomic_write(path, encode_space_character_form())
    return True


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Set Mozkey Space input to half-width in config1.db."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to config1.db",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        changed = apply_halfwidth_space(args.config)
    except (ConfigDbError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
