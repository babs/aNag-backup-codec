#!/usr/bin/env python3
"""Round-trip and parse-quirk tests for backup2json.py / json2backup.py.

Run:
    python3 -m unittest discover -v tests
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # so any future sibling imports inside the script resolve
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(name, None)  # don't leave a half-initialized module cached
        raise
    return mod


backup2json = _load("backup2json")
json2backup = _load("json2backup")


def b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _decode_key(line: str) -> str:
    enc = line[1:].split(":", 1)[0]
    return base64.b64decode(enc).decode("utf-8")


class JsonBakRoundTrip(unittest.TestCase):
    """json -> bak -> json must be deep-equal AND emit only the warnings we expect."""

    def _roundtrip(self, fixture: str, expected_warnings: tuple[str, ...] = ()) -> None:
        original = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            bak = td_p / "out.bak"
            json_out = td_p / "out.json"
            json2backup.convert(FIXTURES / fixture, bak)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                backup2json.convert(bak, json_out)
            got = json.loads(json_out.read_text(encoding="utf-8"))

        self.assertEqual(original, got)
        err_text = err.getvalue()
        if expected_warnings:
            for needle in expected_warnings:
                self.assertIn(needle, err_text, f"missing expected warning {needle!r}")
            # Ensure we didn't gain *unexpected* warnings either: count lines.
            self.assertEqual(
                len(err_text.strip().splitlines()),
                len(expected_warnings),
                f"unexpected warnings in stderr:\n{err_text}",
            )
        else:
            self.assertEqual(err_text, "", f"unexpected warnings:\n{err_text}")

    def test_simple(self) -> None:
        self._roundtrip("simple.json")

    def test_full(self) -> None:
        # `nag-tertiary` carries a display name diverging from id — single expected warning.
        self._roundtrip("full.json", expected_warnings=("divergent name",))


class BakJsonBakStability(unittest.TestCase):
    """The on-disk .bak fixture must reproduce itself byte-for-byte after a round trip.

    After editing any .json fixture, regenerate via `tests/regen_fixtures.sh`
    (three-pass canonicalization — a manual two-step run leaves the .bak
    inconsistent with the sorted JSON and this test will fail).
    """

    def _stability(self, fixture: str) -> None:
        bak_in = (FIXTURES / fixture).read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            json_mid = td_p / "mid.json"
            bak_out = td_p / "out.bak"
            with contextlib.redirect_stderr(io.StringIO()):
                backup2json.convert(FIXTURES / fixture, json_mid)
            json2backup.convert(json_mid, bak_out)
            self.assertEqual(bak_in, bak_out.read_text(encoding="utf-8"))

    def test_simple_bak(self) -> None:
        self._stability("simple.bak")

    def test_full_bak(self) -> None:
        self._stability("full.bak")


class FixturePairConsistency(unittest.TestCase):
    """Pin on-disk .bak ↔ on-disk .json so the two fixture files cannot drift."""

    def _decode_disk_bak(self, bak_name: str) -> dict:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.json"
            with contextlib.redirect_stderr(io.StringIO()):
                backup2json.convert(FIXTURES / bak_name, out)
            return json.loads(out.read_text(encoding="utf-8"))

    def test_simple_pair(self) -> None:
        on_disk_json = json.loads(
            (FIXTURES / "simple.json").read_text(encoding="utf-8")
        )
        decoded = self._decode_disk_bak("simple.bak")
        self.assertEqual(on_disk_json, decoded)

    def test_full_pair(self) -> None:
        on_disk_json = json.loads((FIXTURES / "full.json").read_text(encoding="utf-8"))
        decoded = self._decode_disk_bak("full.bak")
        self.assertEqual(on_disk_json, decoded)


class ParseQuirks(unittest.TestCase):
    """Exercise lenient parsing: blank lines, duplicates, malformed entries."""

    def _decode(self, bak_text: str) -> tuple[dict, str]:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bak"
            out = Path(td) / "out.json"
            src.write_text(bak_text, encoding="utf-8", newline="\n")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                backup2json.convert(src, out)
            return json.loads(out.read_text(encoding="utf-8")), err.getvalue()

    def test_blank_lines_skipped_silently(self) -> None:
        bak = f"\n  \n\t\ns{b64('theme')}:{b64('Material')}\n\n"
        data, err = self._decode(bak)
        self.assertEqual(data["preferences"]["theme"]["value"], "Material")
        self.assertEqual(err, "")

    def test_duplicate_key_last_wins_with_warning(self) -> None:
        bak = f"s{b64('theme')}:{b64('Light')}\ns{b64('theme')}:{b64('Dark')}\n"
        data, err = self._decode(bak)
        self.assertEqual(data["preferences"]["theme"]["value"], "Dark")
        self.assertIn("duplicate", err)

    def test_malformed_line_warned_then_skipped(self) -> None:
        bak = f"this-is-not-an-entry\ns{b64('theme')}:{b64('Material')}\n"
        data, err = self._decode(bak)
        self.assertEqual(data["preferences"]["theme"]["value"], "Material")
        self.assertIn("malformed", err)

    def test_unknown_type_prefix_warned_then_skipped(self) -> None:
        bak = f"x{b64('theme')}:bogus\ns{b64('theme')}:{b64('Material')}\n"
        data, err = self._decode(bak)
        self.assertEqual(data["preferences"]["theme"]["value"], "Material")
        self.assertIn("unknown type", err)

    def test_invalid_boolean_value_warned(self) -> None:
        # Java's PreferenceSerializer.java:182 silently coerces any non-"1" to false.
        # Our Python parser is intentionally stricter — rejects to surface bad data.
        bak = f"b{b64('flag')}:2\nb{b64('flag')}:1\n"
        data, err = self._decode(bak)
        self.assertTrue(data["preferences"]["flag"]["value"])
        self.assertIn("invalid boolean", err)

    def test_invalid_integer_value_warned(self) -> None:
        # Java's Integer.parseInt rejects whitespace, Unicode digits, and trailing
        # garbage; our INT_RE matches that strictness.
        ws = f"i{b64('a')}: 5\n"
        unicode_digit = f"i{b64('b')}:٠\n"  # Arabic-Indic digit zero
        good = f"i{b64('c')}:42\n"
        data, err = self._decode(ws + unicode_digit + good)
        self.assertNotIn("a", data["preferences"])
        self.assertNotIn("b", data["preferences"])
        self.assertEqual(data["preferences"]["c"]["value"], 42)
        self.assertEqual(err.count("invalid integer"), 2)

    def test_invalid_base64_key_warned(self) -> None:
        # `!` is not in the base64 alphabet; validate=True rejects it.
        bak = f"s!!!!:dGVzdA==\ns{b64('theme')}:{b64('Material')}\n"
        data, err = self._decode(bak)
        self.assertEqual(data["preferences"]["theme"]["value"], "Material")
        self.assertIn("base64", err.lower())

    def test_server_field_with_wrong_type_falls_back_to_prefs(self) -> None:
        # `enabled` should be boolean; emit it as a string -> fallback warning.
        key = "Server__nag-x__enabled"
        bak = f"s{b64(key)}:{b64('1')}\n"
        data, err = self._decode(bak)
        self.assertIn("kept in 'preferences'", err)
        self.assertIn(key, data["preferences"])

    def test_orphan_only_type_field(self) -> None:
        key = "Server__ghost__type"
        bak = f"i{b64(key)}:0\n"
        data, _ = self._decode(bak)
        self.assertEqual(data.get("orphan_servers"), ["ghost"])
        self.assertEqual(data["servers"], [])

    def test_divergent_name_preserved(self) -> None:
        key_name = "Server__sid1__name"
        key_url = "Server__sid1__url"
        bak = (
            f"s{b64(key_name)}:{b64('Other Display')}\n"
            f"s{b64(key_url)}:{b64('https://192.0.2.1/cgi-bin/')}\n"
        )
        data, err = self._decode(bak)
        self.assertIn("divergent name", err)
        srv = data["servers"][0]
        self.assertEqual(srv["id"], "sid1")
        self.assertEqual(srv["name"], "Other Display")


class JavaParity(unittest.TestCase):
    """Sanity checks against PreferenceSerializer.java semantics.

    Java emits int32 only via `String.format("i%s:%d", key, v)`; the Python
    encoder currently accepts arbitrary-precision ints. Producing a value
    outside int32 yields a .bak that Java's `Integer.parseInt` will throw on
    at restore time. Tracked in misc/review.md M2.
    """

    INT32_MAX = (1 << 31) - 1
    INT32_MIN = -(1 << 31)

    def test_int32_in_range_emits_clean(self) -> None:
        line = json2backup.encode_entry("k", "integer", self.INT32_MAX)
        self.assertEqual(line.split(":", 1)[1], str(self.INT32_MAX))
        line = json2backup.encode_entry("k", "integer", self.INT32_MIN)
        self.assertEqual(line.split(":", 1)[1], str(self.INT32_MIN))

    # When review.md M2 is fixed, the encoder will raise and unittest will
    # report `unexpectedSuccess` — that is the signal to remove the marker
    # and let this become a plain passing test.
    @unittest.expectedFailure
    def test_int32_overflow_should_be_rejected(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.encode_entry("k", "integer", self.INT32_MAX + 1)

    # When review.md H1 is fixed, this assertion will hold and unittest will
    # report `unexpectedSuccess` — remove the marker at that point.
    @unittest.expectedFailure
    def test_orphan_with_nonzero_type_preserved(self) -> None:
        """review.md H1: orphan with type=2 should round-trip; today silently coerced to 0."""
        src_bak = f"i{b64('Server__ghost__type')}:2\n"
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            in_p = td_p / "in.bak"
            mid_p = td_p / "mid.json"
            out_p = td_p / "out.bak"
            in_p.write_text(src_bak, encoding="utf-8", newline="\n")
            with contextlib.redirect_stderr(io.StringIO()):
                backup2json.convert(in_p, mid_p)
            json2backup.convert(mid_p, out_p)
            self.assertEqual(out_p.read_text(encoding="utf-8"), src_bak)

    def test_lenient_boolean_input_canonicalized_on_emit(self) -> None:
        # Java's restore reads any non-"1" as false. Our encoder still emits
        # only "0"/"1", so a Java-saved bak with non-canonical bools (if any
        # ever existed) would not round-trip identically — but the resulting
        # SharedPreferences state is preserved.
        self.assertEqual(
            json2backup.encode_entry("k", "boolean", False).rsplit(":", 1)[1], "0"
        )
        self.assertEqual(
            json2backup.encode_entry("k", "boolean", True).rsplit(":", 1)[1], "1"
        )


class EncoderTypeChecks(unittest.TestCase):
    """json2backup must reject mismatched types early."""

    def test_bool_rejected_where_int_expected(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.encode_entry("k", "integer", True)

    def test_str_rejected_where_bool_expected(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.encode_entry("k", "boolean", "1")

    def test_unknown_type_name(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.encode_entry("k", "double", 1.0)

    def test_int_rejected_where_str_expected(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.encode_entry("k", "string", 42)

    def test_unknown_server_field(self) -> None:
        with self.assertRaises(ValueError):
            json2backup.emit_server_lines({"id": "x", "bogus": 1})

    def test_password_null_omitted(self) -> None:
        lines = json2backup.emit_server_lines(
            {"id": "x", "url": "https://192.0.2.1/", "password": None}
        )
        self.assertFalse(any("__password" in line for line in lines))

    def test_password_string_emitted(self) -> None:
        lines = json2backup.emit_server_lines(
            {
                "id": "x",
                "url": "https://192.0.2.1/",
                "password": "p@ss/+=",  # pragma: allowlist secret
            }
        )
        password_lines = [line for line in lines if "__password" in _decode_key(line)]
        self.assertEqual(len(password_lines), 1)
        # value round-trips losslessly through base64
        enc_value = password_lines[0].split(":", 1)[1]
        self.assertEqual(base64.b64decode(enc_value).decode("utf-8"), "p@ss/+=")


class JsonInputValidation(unittest.TestCase):
    """json2backup.convert must reject malformed JSON shapes early and clearly."""

    def _convert(self, payload: object) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.json"
            out = Path(td) / "out.bak"
            src.write_text(json.dumps(payload), encoding="utf-8")
            json2backup.convert(src, out)

    def test_top_level_not_object_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "top-level JSON object"):
            self._convert(["not", "an", "object"])

    def test_preferences_not_object_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "'preferences' must be an object"):
            self._convert({"preferences": []})

    def test_servers_not_list_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "'servers' must be a list"):
            self._convert({"servers": {}})

    def test_orphan_servers_not_list_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "'orphan_servers' must be a list"):
            self._convert({"orphan_servers": {}})

    def test_pref_entry_missing_keys_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, r"expected \{'type', 'value'\}"):
            self._convert({"preferences": {"k": "raw-value-not-wrapped"}})

    def test_server_entry_not_object_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "servers entry"):
            self._convert({"servers": ["scalar"]})

    def test_server_missing_id_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing 'id'"):
            self._convert({"servers": [{"url": "https://192.0.2.1/"}]})

    def test_orphan_entry_not_string_rejects(self) -> None:
        with self.assertRaisesRegex(ValueError, "orphan_servers entry"):
            self._convert({"orphan_servers": [123]})


class SplitServerKeyEdges(unittest.TestCase):
    """`Server__`-prefixed keys with non-canonical shape fall through to prefs."""

    def test_no_double_underscore_separator(self) -> None:
        # `Server__name-without-suffix` has no `__` after the prefix.
        key = "Server__lonely"
        bak = f"s{b64(key)}:{b64('value')}\n"
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bak"
            out = Path(td) / "out.json"
            src.write_text(bak, encoding="utf-8", newline="\n")
            with contextlib.redirect_stderr(io.StringIO()):
                backup2json.convert(src, out)
            data = json.loads(out.read_text(encoding="utf-8"))
        # Falls through to preferences (full key kept verbatim).
        self.assertEqual(data["preferences"][key]["value"], "value")
        self.assertEqual(data["servers"], [])

    def test_unknown_server_field_falls_through_to_prefs(self) -> None:
        # `Server__sid__bogus` — `bogus` not in SERVER_FIELDS.
        key = "Server__sid__bogus"
        bak = f"s{b64(key)}:{b64('value')}\n"
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bak"
            out = Path(td) / "out.json"
            src.write_text(bak, encoding="utf-8", newline="\n")
            with contextlib.redirect_stderr(io.StringIO()):
                backup2json.convert(src, out)
            data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["preferences"][key]["value"], "value")
        self.assertEqual(data["servers"], [])


class CliStdoutPath(unittest.TestCase):
    """Both scripts default to stdout when -o is omitted; cover the print path."""

    def test_backup2json_stdout(self) -> None:
        bak = f"s{b64('theme')}:{b64('Material')}\n"
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bak"
            src.write_text(bak, encoding="utf-8", newline="\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                backup2json.convert(src, None)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["preferences"]["theme"]["value"], "Material")

    def test_json2backup_stdout(self) -> None:
        payload = {"preferences": {"theme": {"type": "string", "value": "Material"}}}
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.json"
            src.write_text(json.dumps(payload), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                json2backup.convert(src, None)
        self.assertEqual(buf.getvalue(), f"s{b64('theme')}:{b64('Material')}\n")


class DuplicateServerField(unittest.TestCase):
    """backup2json warns on duplicate Server__<sid>__<field> entries (last wins)."""

    def test_duplicate_server_field_warned(self) -> None:
        key = "Server__sid1__url"
        bak = (
            f"s{b64(key)}:{b64('https://192.0.2.1/cgi-bin/')}\n"
            f"s{b64(key)}:{b64('https://192.0.2.2/cgi-bin/')}\n"
        )
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bak"
            out = Path(td) / "out.json"
            src.write_text(bak, encoding="utf-8", newline="\n")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                backup2json.convert(src, out)
            data = json.loads(out.read_text(encoding="utf-8"))
        self.assertIn("duplicate server field", err.getvalue())
        self.assertEqual(data["servers"][0]["url"], "https://192.0.2.2/cgi-bin/")


if __name__ == "__main__":
    unittest.main()
