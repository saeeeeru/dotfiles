#!/usr/bin/env python3
"""Verify Mozkey config1.db half-width Space editing.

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
sys.path.insert(0, str(ROOT))

import config1_space  # noqa: E402


def encode_varint_field(field_number: int, value: int) -> bytes:
    tag = (field_number << 3) | config1_space.WIRE_VARINT
    return config1_space.encode_varint(tag) + config1_space.encode_varint(value)


def encode_len_field(field_number: int, payload: bytes) -> bytes:
    tag = (field_number << 3) | config1_space.WIRE_LEN
    return (
        config1_space.encode_varint(tag)
        + config1_space.encode_varint(len(payload))
        + payload
    )


def fail(message: str) -> None:
    raise AssertionError(message)


def test_fresh_creation(tmp: Path) -> None:
    path = tmp / "fresh" / "config1.db"
    changed = config1_space.apply_halfwidth_space(path)
    if not changed:
        fail("fresh creation should write config1.db")
    data = path.read_bytes()
    if data != config1_space.encode_space_character_form():
        fail(f"fresh config bytes mismatch: {data!r}")
    if config1_space.space_character_form_values(data) != [
        config1_space.FUNDAMENTAL_HALF_WIDTH
    ]:
        fail("fresh config did not store FUNDAMENTAL_HALF_WIDTH")


def test_preserve_existing_fields(tmp: Path) -> None:
    path = tmp / "existing" / "config1.db"
    path.parent.mkdir(parents=True)
    # punctuation_method = 45, custom_keymap_table = 42, unknown field 200,
    # and space_character_form = FUNDAMENTAL_FULL_WIDTH (1).
    original = b"".join(
        [
            encode_varint_field(45, 1),
            encode_len_field(42, b"Direct\tA\tInsertCharacter"),
            encode_varint_field(200, 7),
            encode_varint_field(47, 1),
            encode_len_field(54, b"rule"),
        ]
    )
    path.write_bytes(original)
    changed = config1_space.apply_halfwidth_space(path)
    if not changed:
        fail("existing FULL_WIDTH config should be rewritten")
    updated = path.read_bytes()
    fields = config1_space.iter_fields(updated)
    preserved = [raw for number, _wire, raw, _value in fields if number != 47]
    expected_preserved = [
        raw
        for number, _wire, raw, _value in config1_space.iter_fields(original)
        if number != 47
    ]
    if preserved != expected_preserved:
        fail("existing non-space fields were not preserved")
    if config1_space.space_character_form_values(updated) != [
        config1_space.FUNDAMENTAL_HALF_WIDTH
    ]:
        fail("existing config was not updated to FUNDAMENTAL_HALF_WIDTH")
    if encode_varint_field(45, 1) not in updated:
        fail("punctuation_method field disappeared")
    if encode_len_field(42, b"Direct\tA\tInsertCharacter") not in updated:
        fail("custom_keymap_table field disappeared")


def test_idempotent(tmp: Path) -> None:
    path = tmp / "idempotent" / "config1.db"
    path.parent.mkdir(parents=True)
    original = b"".join(
        [
            encode_varint_field(3, 1),
            config1_space.encode_space_character_form(),
            encode_len_field(42, b"keymap"),
        ]
    )
    path.write_bytes(original)
    before = path.stat()
    changed = config1_space.apply_halfwidth_space(path)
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
        config1_space.apply_halfwidth_space(path)
    except config1_space.ConfigDbError:
        if path.read_bytes() != broken:
            fail("broken config1.db was overwritten")
        return
    fail("broken config1.db should raise ConfigDbError")


def test_cli_and_atomic_mode(tmp: Path) -> None:
    path = tmp / "cli" / "config1.db"
    result = subprocess.run(
        [sys.executable, str(ROOT / "config1_space.py"), "--config", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or result.stdout.strip() != "changed":
        fail(f"cli fresh run failed: {result.returncode} {result.stdout} {result.stderr}")
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode):
        fail("cli did not create a regular file")
    again = subprocess.run(
        [sys.executable, str(ROOT / "config1_space.py"), "--config", str(path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if again.returncode != 0 or again.stdout.strip() != "unchanged":
        fail(f"cli idempotent run failed: {again.returncode} {again.stdout} {again.stderr}")


def render_script() -> str:
    source = (REPO / "run_onchange_after_45_set-mozkey-halfwidth-space.sh.tmpl").read_text()
    rendered = source.replace(
        "{{ .chezmoi.sourceDir | quote }}",
        '"/tmp/dotfiles"',
    ).replace(
        '{{ include "mozkey/config1_space.py" | sha256sum }}',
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
    script = REPO / "run_onchange_after_45_set-mozkey-halfwidth-space.sh.tmpl"
    # The Darwin guard is the first runtime check after set -eu; render it.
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
    if not script.exists():
        fail("missing chezmoi script template")


def main() -> int:
    tests = [
        test_fresh_creation,
        test_preserve_existing_fields,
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
    print("ok: mozkey config1.db half-width space")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
