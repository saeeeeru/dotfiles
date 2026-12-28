#!/usr/bin/env python3
"""Set Mozkey/Mozc Space, "?" and "!" input to half-width in config1.db.

config1.db is a binary protobuf of mozc.config.Config. This script edits
the wire format directly so other stored fields stay intact. Standard
library only.

Verified against koyasi777/mozkey v1.4.0 src/protocol/config.proto:
  optional FundamentalCharacterForm space_character_form = 47
  FUNDAMENTAL_HALF_WIDTH = 2
  repeated CharacterFormRule character_form_rules = 54
  CharacterFormRule { group = 1, preedit_character_form = 2,
                      conversion_character_form = 3 }
  CharacterForm { HALF_WIDTH = 0, FULL_WIDTH = 1, LAST_FORM = 2 }
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

SPACE_CHARACTER_FORM_FIELD = 47
FUNDAMENTAL_HALF_WIDTH = 2
CHARACTER_FORM_RULES_FIELD = 54
RULE_GROUP_FIELD = 1
RULE_PREEDIT_FIELD = 2
RULE_CONVERSION_FIELD = 3
HALF_WIDTH = 0
FULL_WIDTH = 1
LAST_FORM = 2
HALF_WIDTH_SYMBOLS = "?!"
WIRE_VARINT = 0
WIRE_64BIT = 1
WIRE_LEN = 2
WIRE_START_GROUP = 3
WIRE_END_GROUP = 4
WIRE_32BIT = 5

DEFAULT_CONFIG_PATH = (
    Path.home() / "Library" / "Application Support" / "Mozc" / "config1.db"
)


class CharacterFormRule(NamedTuple):
    group: str
    preedit: int
    conversion: int


# Mozc applies these while config1.db stores no rule, and drops all of them
# once it stores one. Mirrors CharacterFormManager::SetDefaultRule.
DEFAULT_CHARACTER_FORM_RULES = (
    CharacterFormRule("ア", FULL_WIDTH, FULL_WIDTH),
    CharacterFormRule("A", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("0", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("(){}[]", FULL_WIDTH, LAST_FORM),
    CharacterFormRule(".,", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("。、", FULL_WIDTH, FULL_WIDTH),
    CharacterFormRule("・「」", FULL_WIDTH, FULL_WIDTH),
    CharacterFormRule("\"'", FULL_WIDTH, LAST_FORM),
    CharacterFormRule(":;", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("#%&@$^_|`\\", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("~", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("<>=+-/*", FULL_WIDTH, LAST_FORM),
    CharacterFormRule("?!", FULL_WIDTH, LAST_FORM),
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


def encode_varint_field(field_number: int, value: int) -> bytes:
    tag = (field_number << 3) | WIRE_VARINT
    return encode_varint(tag) + encode_varint(value)


def encode_len_field(field_number: int, payload: bytes) -> bytes:
    tag = (field_number << 3) | WIRE_LEN
    return encode_varint(tag) + encode_varint(len(payload)) + payload


def encode_space_character_form(value: int = FUNDAMENTAL_HALF_WIDTH) -> bytes:
    return encode_varint_field(SPACE_CHARACTER_FORM_FIELD, value)


def encode_character_form_rule(rule: CharacterFormRule) -> bytes:
    payload = (
        encode_len_field(RULE_GROUP_FIELD, rule.group.encode("utf-8"))
        + encode_varint_field(RULE_PREEDIT_FIELD, rule.preedit)
        + encode_varint_field(RULE_CONVERSION_FIELD, rule.conversion)
    )
    return encode_len_field(CHARACTER_FORM_RULES_FIELD, payload)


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


def _decode_character_form_rule(raw: bytes) -> CharacterFormRule:
    _tag, index = decode_varint(raw, 0)
    _length, index = decode_varint(raw, index)
    group = ""
    forms = {RULE_PREEDIT_FIELD: FULL_WIDTH, RULE_CONVERSION_FIELD: FULL_WIDTH}
    for field_number, wire_type, field_raw, value in iter_fields(raw[index:]):
        if field_number == RULE_GROUP_FIELD and wire_type == WIRE_LEN:
            _, start = decode_varint(field_raw, 1)
            try:
                group = field_raw[start:].decode("utf-8")
            except UnicodeDecodeError as error:
                raise ConfigDbError("character form group is not UTF-8") from error
        elif field_number in forms and value is not None:
            forms[field_number] = value
        else:
            raise ConfigDbError("unexpected character_form_rules entry")
    return CharacterFormRule(
        group, forms[RULE_PREEDIT_FIELD], forms[RULE_CONVERSION_FIELD]
    )


def character_form_rules(data: bytes) -> list[CharacterFormRule]:
    rules: list[CharacterFormRule] = []
    for field_number, wire_type, raw, _value in iter_fields(data):
        if field_number != CHARACTER_FORM_RULES_FIELD:
            continue
        if wire_type != WIRE_LEN:
            raise ConfigDbError("character_form_rules is not a message")
        rules.append(_decode_character_form_rule(raw))
    return rules


def with_halfwidth_symbols(
    rules: list[CharacterFormRule],
) -> list[CharacterFormRule]:
    """Give HALF_WIDTH_SYMBOLS one half-width rule, last in the list.

    Mozc keeps one form per character, so the symbols leave any group they
    shared and the remaining characters keep that group's forms.
    """
    out: list[CharacterFormRule] = []
    for rule in rules:
        rest = "".join(ch for ch in rule.group if ch not in HALF_WIDTH_SYMBOLS)
        if rest == rule.group:
            out.append(rule)
        elif rest:
            out.append(rule._replace(group=rest))
    out.append(CharacterFormRule(HALF_WIDTH_SYMBOLS, HALF_WIDTH, HALF_WIDTH))
    return out


def set_halfwidth(data: bytes) -> bytes:
    """Return config bytes with half-width Space and HALF_WIDTH_SYMBOLS.

    Other fields keep their original encoding and order. The space form and
    the character form rules are rewritten at the end of the message.
    """
    fields = iter_fields(data)
    current_rules = character_form_rules(data)
    rules = with_halfwidth_symbols(
        current_rules or list(DEFAULT_CHARACTER_FORM_RULES)
    )
    if (
        space_character_form_values(data) == [FUNDAMENTAL_HALF_WIDTH]
        and rules == current_rules
    ):
        return data

    rewritten = (SPACE_CHARACTER_FORM_FIELD, CHARACTER_FORM_RULES_FIELD)
    out = bytearray()
    for field_number, _wire_type, raw, _value in fields:
        if field_number not in rewritten:
            out.extend(raw)
    for rule in rules:
        out.extend(encode_character_form_rule(rule))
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


def apply_halfwidth(path: Path) -> bool:
    """Write the half-width settings into path. Return True if it changed."""
    exists = path.exists()
    original = path.read_bytes() if exists else b""
    try:
        updated = set_halfwidth(original)
    except ConfigDbError as error:
        raise ConfigDbError(f"{path}: {error}") from error
    if exists and updated == original:
        return False
    atomic_write(path, updated)
    return True


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Set Mozkey Space, "?" and "!" input to half-width in config1.db.'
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
        changed = apply_halfwidth(args.config)
    except (ConfigDbError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
