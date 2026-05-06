# Backup tools

Convert preference backups (`.bak`) to/from a hybrid JSON format. Useful for inspection, diffing, bulk edits, and migrations.

## Backup format

Custom line-based format. One entry per line:

```
<type><base64(key)>:<value>
```

| Prefix | Type    | Value encoding              |
|--------|---------|-----------------------------|
| `b`    | boolean | `1` or `0` (raw)            |
| `i`    | integer | decimal ASCII (raw)         |
| `s`    | string  | standard base64 of UTF-8    |

Keys are always standard base64. The base64 alphabet is RFC 4648 (`+/`, `=` padding, no line wrapping). Numeric-looking values stored under type `string` must keep the `string` type — auto-coercing them to `integer` will break restore.

## JSON shape

```json
{
  "format": 1,
  "preferences": {
    "theme":        {"type": "string",  "value": "Material"},
    "http_timeout": {"type": "string",  "value": "20"},
    "pref_format":  {"type": "integer", "value": 3},
    "show_refresh_icon": {"type": "boolean", "value": true}
  },
  "servers": [
    {
      "id": "site-pri",
      "url": "https://192.0.2.1/cgi-bin/",
      "username": "admin",
      "type": 0,
      "enabled": true,
      "insecurecert": true,
      "quickauth": false,
      "password": null
    }
  ],
  "orphan_servers": ["leftover-name"]
}
```

- `preferences` — typed-flat. Preserves the `string`-vs-`integer` distinction losslessly.
- `servers` — native objects. Schema is fixed, so values are unwrapped.
  - `id` — server name (the `<name>` segment in `Server__<name>__<field>`).
  - `name` field is omitted when it would equal `id`; emitted explicitly otherwise.
  - `password: null` means "skip on restore" (matches the password-stripped export). Replace with a string to restore.
- `orphan_servers` — stub entries with only `Server__<name>__type=0` (leftovers from rename/delete).

## Finite-domain prefs (enums)

Backup files store raw integers/strings; meanings come from the Android source. Recap of values you'll meet most often. **Source of truth is the Java code** — keep this table in sync if either side changes.

| Pref key | Type | Values | Meaning |
|---|---|---|---|
| `pref_format` | integer | `0`–`3` | Schema version. `3` = current. |
| `Server__<sid>__type` | integer | `0` Icinga/Nagios HTML · `1` Icinga 1.6+ JSON · `2` Opsview · `3` Eyes of Network · `4` Thruk · `5` Icinga 2 API | Monitoring backend per server. `0` is the legacy default; orphan stubs always carry `0`. |
| `theme` | string | `Material` · `Dark` · `Light` · `Force Black` | UI theme. |
| `icon_theme` | string | `` (colored, default) · `_bnw` (B&W) · `_colorblind` | Suffix appended to icon asset names. |
| `crash_report_type` | string | `default` · `disabled` · `notification` | Crash-reporter mode. |
| `welcome_dialog` | integer | app `versionCode` | Last "What's New" shown; triggers re-display when ≠ current. |
| `swipe_action_left` / `swipe_action_right` | string | `ack` · `recheck` · `autosilence` · `setdowntime` | Row swipe handler. |
| `notification_criteria` | string | `never` · `critical` · `warning` · `unknown` | Service-state notify threshold. |
| `notification_host_criteria` | string | `never` · `down` · `unreachable` | Host-state notify threshold. |
| `notification_method` | string | `none` · `vibration` · `sound` · `both` · `sound_only` | Alert channel. |
| `notification_priority` | string | `min` · `low` · `default` · `high` · `max` | Android notification priority. |
| `display_criteria` | string | `all` · `warning` · `critical` | List filter override. |

> **`EditTextPreference` trap**: numeric-looking values like `http_timeout="20"` are stored as type `string`, **not** `integer`. Auto-coercing breaks restore. The hybrid JSON keeps the `type` field explicit for this reason.

Source-of-truth pointers (closed-source app — values verified at the time of writing):
- Server `type` integers: `Preferences/PreferenceInstance.dropDownType[]`
- Theme strings: `Preferences.Themes`
- Other finite-domain prefs (`*_VALUES` arrays): `activities/Preferences.java`

## Scripts

### `backup2json.py` — `.bak` → JSON

```bash
./backup2json.py path/to/file.bak -o backup.json
./backup2json.py path/to/file.bak                      # writes to stdout
```

Behavior:
- Skips blank/whitespace-only lines silently.
- Warns and skips malformed lines instead of aborting.
- Warns on duplicate keys (last write wins).
- Server fields with unexpected types fall back to `preferences` (warned) — keeps the round-trip lossless.

### `json2backup.py` — JSON → `.bak`

```bash
./json2backup.py backup.json -o restored.bak
./json2backup.py backup.json                           # writes to stdout
```

Behavior:
- Emits `preferences`, then `servers`, then `orphan_servers`.
- Server `name` defaults to `id` unless overridden.
- `password: null` ⇒ field omitted; any string ⇒ emitted as `Server__<id>__password`.
- Validates types strictly (rejects `bool` where `int` is expected, etc.).

## Round-trip

`bak → json → bak` is byte-stable modulo:
- duplicate-key dedup,
- ordering (preferences sorted alphabetically; servers in array order; orphans last),
- whitespace-only lines (dropped).

Verify (one-shot sanity check):

```bash
./backup2json.py input.bak -o tmp.json
./json2backup.py tmp.json -o tmp.bak
diff <(grep -v '^[[:space:]]*$' input.bak | sort -u) <(sort -u tmp.bak)
```

For test fixture regeneration after editing `tests/fixtures/*.json`, run `tests/regen_fixtures.sh` instead — it does the three-pass canonicalization needed to keep `.bak` and sorted `.json` consistent.

## Use on the device

1. Export from the app: **Preferences → Backup / restore prefs. → Backup**. File lands in `/sdcard/aNag/aNag-<ISO_DATE>.bak` (pre-Android Q) or a SAF-picked location (Q+).
2. Pull, edit as JSON, push back, then **Restore** in the same screen.

## Requirements

Python 3.9+. No third-party dependencies — the scripts and tests are intentionally stdlib-only despite the project's general `uv` + `pyproject.toml` convention.

## Development

Run the test suite:

```bash
python3 -m unittest discover -v tests
```

After editing any fixture under `tests/fixtures/`, regenerate the matching `.bak` with `tests/regen_fixtures.sh`.

A `.pre-commit-config.yaml` is provided for this subdirectory. Because the surrounding repo has its own root, the hook is **not** installed automatically on `git commit` — run it explicitly:

```bash
pre-commit run --all-files
```
