#!/usr/bin/env python3
"""Verify Mozkey config1.db half-width editing.

Python standard library only. From the repo root:

    python3 mozkey/check.py
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

import config1_halfwidth as config1  # noqa: E402
from config1_halfwidth import (  # noqa: E402
    FULL_WIDTH,
    HALF_WIDTH,
    LAST_FORM,
    CharacterFormRule,
    encode_len_field,
    encode_varint_field,
)

SCRIPT_TEMPLATE = REPO / "run_onchange_after_45_set-mozkey-halfwidth.sh.tmpl"
HALF_WIDTH_MARKS = CharacterFormRule("?!", HALF_WIDTH, HALF_WIDTH)
REWRITTEN_FIELDS = (47, 54)


def fail(message: str) -> None:
    raise AssertionError(message)


def other_fields(data: bytes) -> list[bytes]:
    return [
        raw
        for number, _wire, raw, _value in config1.iter_fields(data)
        if number not in REWRITTEN_FIELDS
    ]


def test_fresh_creation(tmp: Path) -> None:
    path = tmp / "fresh" / "config1.db"
    if not config1.apply_halfwidth(path):
        fail("fresh creation should write config1.db")
    data = path.read_bytes()
    if config1.space_character_form_values(data) != [
        config1.FUNDAMENTAL_HALF_WIDTH
    ]:
        fail("fresh config did not store FUNDAMENTAL_HALF_WIDTH")
    defaults = list(config1.DEFAULT_CHARACTER_FORM_RULES)
    expected = defaults[:-1] + [HALF_WIDTH_MARKS]
    if config1.character_form_rules(data) != expected:
        fail("fresh config should keep Mozc default rules with half-width '?!'")


def test_preserve_existing_fields(tmp: Path) -> None:
    path = tmp / "existing" / "config1.db"
    path.parent.mkdir(parents=True)
    # punctuation_method = 45, custom_keymap_table = 42, unknown field 200,
    # and space_character_form = FUNDAMENTAL_FULL_WIDTH (1).
    original = b"".join(
        [
            encode_varint_field(45, 1),
            encode_len_field(42, b"Direct\tA\tInsertCharacter"),
            config1.encode_character_form_rule(
                CharacterFormRule("A", FULL_WIDTH, HALF_WIDTH)
            ),
            config1.encode_character_form_rule(
                CharacterFormRule("?!", FULL_WIDTH, LAST_FORM)
            ),
            encode_varint_field(200, 7),
            encode_varint_field(47, 1),
            encode_len_field(137, b"font"),
        ]
    )
    path.write_bytes(original)
    if not config1.apply_halfwidth(path):
        fail("existing FULL_WIDTH config should be rewritten")
    updated = path.read_bytes()
    if other_fields(updated) != other_fields(original):
        fail("fields other than space and character form were not preserved")
    if config1.space_character_form_values(updated) != [
        config1.FUNDAMENTAL_HALF_WIDTH
    ]:
        fail("existing config was not updated to FUNDAMENTAL_HALF_WIDTH")
    if config1.character_form_rules(updated) != [
        CharacterFormRule("A", FULL_WIDTH, HALF_WIDTH),
        HALF_WIDTH_MARKS,
    ]:
        fail("'?!' should become half-width and other rules keep their forms")


def test_marks_leave_other_groups(tmp: Path) -> None:
    path = tmp / "marks" / "config1.db"
    path.parent.mkdir(parents=True)
    path.write_bytes(
        config1.encode_character_form_rule(
            CharacterFormRule("?", FULL_WIDTH, HALF_WIDTH)
        )
        + config1.encode_character_form_rule(
            CharacterFormRule("~!", FULL_WIDTH, LAST_FORM)
        )
    )
    config1.apply_halfwidth(path)
    if config1.character_form_rules(path.read_bytes()) != [
        CharacterFormRule("~", FULL_WIDTH, LAST_FORM),
        HALF_WIDTH_MARKS,
    ]:
        fail("'?' and '!' should move into one half-width rule")


def test_idempotent(tmp: Path) -> None:
    path = tmp / "idempotent" / "config1.db"
    path.parent.mkdir(parents=True)
    original = config1.set_halfwidth(
        encode_varint_field(3, 1) + encode_len_field(42, b"keymap")
    )
    path.write_bytes(original)
    before = path.stat()
    changed = config1.apply_halfwidth(path)
    after = path.stat()
    if changed:
        fail("already half-width config should not be rewritten")
    if path.read_bytes() != original:
        fail("idempotent run changed config bytes")
    if after.st_mtime_ns != before.st_mtime_ns:
        fail("idempotent run rewrote config1.db")


def test_broken_file_is_left_alone(tmp: Path) -> None:
    path = tmp / "broken" / "config1.db"
    path.parent.mkdir(parents=True)
    broken = b"\x80"
    path.write_bytes(broken)
    try:
        config1.apply_halfwidth(path)
    except config1.ConfigDbError:
        if path.read_bytes() != broken:
            fail("broken config1.db was overwritten")
        return
    fail("broken config1.db should raise ConfigDbError")


def test_cli_and_atomic_mode(tmp: Path) -> None:
    path = tmp / "cli" / "config1.db"
    command = [
        sys.executable,
        "-B",
        str(ROOT / "config1_halfwidth.py"),
        "--config",
        str(path),
    ]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0 or result.stdout.strip() != "changed":
        fail(f"cli fresh run failed: {result.returncode} {result.stdout} {result.stderr}")
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode):
        fail("cli did not create a regular file")
    again = subprocess.run(command, check=False, capture_output=True, text=True)
    if again.returncode != 0 or again.stdout.strip() != "unchanged":
        fail(f"cli idempotent run failed: {again.returncode} {again.stdout} {again.stderr}")


def render_script() -> str:
    rendered = SCRIPT_TEMPLATE.read_text().replace(
        "{{ .chezmoi.sourceDir | quote }}",
        '"/tmp/dotfiles"',
    ).replace(
        '{{ include "mozkey/config1_halfwidth.py" | sha256sum }}',
        "deadbeef",
    )
    if "{{" in rendered or "}}" in rendered:
        fail("script template still contains unrendered directives")
    return rendered


def test_shell_syntax() -> None:
    rendered = render_script()
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as handle:
        handle.write(rendered)
        script_path = handle.name
    try:
        syntax = subprocess.run(
            ["sh", "-n", script_path],
            check=False,
            capture_output=True,
            text=True,
        )
        if syntax.returncode != 0:
            fail(f"sh -n failed: {syntax.stderr}")
        shellcheck = subprocess.run(
            ["shellcheck", "-s", "sh", script_path],
            check=False,
            capture_output=True,
            text=True,
        )
        if shellcheck.returncode != 0:
            fail(f"shellcheck failed: {shellcheck.stdout}{shellcheck.stderr}")
    finally:
        os.unlink(script_path)

    install_script = REPO / "run_onchange_after_40_install-mozkey.sh"
    syntax = subprocess.run(
        ["sh", "-n", str(install_script)],
        check=False,
        capture_output=True,
        text=True,
    )
    if syntax.returncode != 0:
        fail(f"install script sh -n failed: {syntax.stderr}")


def test_linux_noop() -> None:
    if os.uname().sysname == "Darwin":
        return
    rendered = render_script()
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as handle:
        handle.write(rendered)
        script_path = handle.name
    try:
        result = subprocess.run(
            ["sh", script_path],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            fail(f"non-Darwin script should exit 0: {result.stderr}")
    finally:
        os.unlink(script_path)


def main() -> int:
    tests = [
        test_fresh_creation,
        test_preserve_existing_fields,
        test_marks_leave_other_groups,
        test_idempotent,
        test_broken_file_is_left_alone,
        test_cli_and_atomic_mode,
    ]
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        for test in tests:
            test(tmp)
    test_shell_syntax()
    test_linux_noop()
    print("ok: mozkey config1.db half-width space and '?!'")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
