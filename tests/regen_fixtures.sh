#!/usr/bin/env bash
# Regenerate test fixtures after editing any .json under tests/fixtures/.
#
# Three passes are needed because json2backup emits in JSON insertion order
# while backup2json sorts prefs alphabetically — we end with both files
# matching the canonical (sorted) form.
set -euo pipefail

cd "$(dirname "$0")/.."

shopt -s nullglob
for json in tests/fixtures/*.json; do
    bak="${json%.json}.bak"

    ./json2backup.py "${json}" -o "${bak}"
    ./backup2json.py "${bak}"  -o "${json}" 2>/dev/null
    ./json2backup.py "${json}" -o "${bak}"
done

echo "Fixtures regenerated:"
ls -1 tests/fixtures/*.json tests/fixtures/*.bak
