#!/bin/sh
# Rebuild everything from nothing in a fresh temp folder and compare with expected_output.txt.
set -e
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
cp "$here/make_fake_logs.py" "$here/cache_audit.py" "$here/test_cache_audit.py" "$tmp/"
cd "$tmp"
python3 -m unittest -q test_cache_audit
python3 make_fake_logs.py fake_logs > /dev/null
python3 cache_audit.py fake_logs > got.txt
python3 cache_audit.py fake_logs --read-mult 0.05 | tail -1 >> got.txt
python3 cache_audit.py fake_logs --no-compact | tail -1 >> got.txt
if diff -u "$here/expected_output.txt" got.txt; then echo "OK: output matches expected_output.txt"; else echo "MISMATCH"; exit 1; fi
