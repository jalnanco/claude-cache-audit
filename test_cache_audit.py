#!/usr/bin/env python3
"""Unit tests for the compaction check in cache_audit.py.  Run: python3 -m unittest test_cache_audit"""
import json, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cache_audit as ca

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
READ = 0.1


def row(minute, rid, read, write, ttl="1h"):
    return {"at": T0 + timedelta(minutes=minute), "id": rid, "read": read, "write": write, "input": 3, "ttl": ttl}


def reasons(chains, compacts=None):
    flagged, _, wasted = ca.audit(chains, READ, 5000, compacts)
    return {mid: (why.split(" (")[0], avoidable, extra) for _, _, mid, _, why, extra, avoidable in flagged}, wasted


class CompactionTest(unittest.TestCase):
    def setUp(self):
        # 1-hour cache, no pause anywhere: the only rebuild is right after the compaction
        self.chains = {("s", "main"): [row(0, "r1", 0, 100000), row(2, "r2", 100000, 1000), row(4, "r3", 0, 20000)]}
        self.compacts = {("s", "main"): [(T0 + timedelta(minutes=3), "auto")]}

    def test_rewrite_after_compaction_is_not_avoidable(self):
        got, wasted = reasons(self.chains, self.compacts)
        self.assertEqual(got["r3"], ("after compaction", False, 0.0))
        self.assertEqual(wasted, 0.0)

    def test_without_boundaries_it_counts_like_v1(self):
        got, wasted = reasons(self.chains, None)
        self.assertEqual(got["r3"][:2], ("prefix changed", True))
        self.assertAlmostEqual(wasted, 20000 * (2.0 - READ))

    def test_compaction_wins_over_a_long_pause(self):
        chains = {("s", "main"): [row(0, "r1", 0, 50000), row(90, "r2", 0, 12000)]}
        compacts = {("s", "main"): [(T0 + timedelta(minutes=89), "manual")]}
        got, _ = reasons(chains, compacts)
        self.assertEqual(got["r2"][:2], ("after compaction", False))
        got, _ = reasons(chains, None)
        self.assertEqual(got["r2"][:2], ("pause > TTL", True))

    def test_pause_without_compaction_stays_avoidable(self):
        chains = {("s", "main"): [row(0, "r1", 0, 50000), row(90, "r2", 0, 50000)]}
        # the only boundary comes after r2, so it says nothing about r2
        got, _ = reasons(chains, {("s", "main"): [(T0 + timedelta(minutes=95), "auto")]})
        self.assertEqual(got["r2"][:2], ("pause > TTL", True))

    def test_old_boundary_does_not_excuse_a_later_rebuild(self):
        chains = {("s", "main"): self.chains[("s", "main")] + [row(6, "r4", 21000, 300), row(8, "r5", 1000, 25000)]}
        got, _ = reasons(chains, self.compacts)
        self.assertEqual(got["r3"][0], "after compaction")
        self.assertEqual(got["r5"][:2], ("prefix changed", True))

    def test_boundary_in_another_chain_is_ignored(self):
        got, _ = reasons(self.chains, {("other", "main"): self.compacts[("s", "main")],
                                       ("s", "sub1"): self.compacts[("s", "main")]})
        self.assertEqual(got["r3"][:2], ("prefix changed", True))

    def test_boundary_exactly_at_previous_call_is_not_between(self):
        got, _ = reasons(self.chains, {("s", "main"): [(T0 + timedelta(minutes=2), "auto")]})
        self.assertEqual(got["r3"][0], "prefix changed")
        got, _ = reasons(self.chains, {("s", "main"): [(T0 + timedelta(minutes=4), "auto")]})
        self.assertEqual(got["r3"][0], "after compaction")


class LoadTest(unittest.TestCase):
    def test_load_reads_compact_boundary_lines(self):
        lines = [
            {"type": "assistant", "timestamp": "2026-01-05T09:00:00Z", "sessionId": "s",
             "message": {"id": "m1", "usage": {"cache_creation_input_tokens": 9000}}},
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-01-05T09:01:00Z",
             "sessionId": "s", "compactMetadata": {"trigger": "auto", "preTokens": 9000, "postTokens": 2000}},
            {"type": "assistant", "timestamp": "2026-01-05T09:02:00Z", "sessionId": "s",
             "message": {"id": "m2", "usage": {"cache_creation_input_tokens": 6000}}},
        ]
        with tempfile.TemporaryDirectory() as d:
            Path(d, "s.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
            chains, compacts = ca.load(d)
        self.assertEqual([r["id"] for r in chains[("s", "main")]], ["m1", "m2"])
        self.assertEqual(compacts[("s", "main")], [(datetime(2026, 1, 5, 9, 1, tzinfo=timezone.utc), "auto")])
        got, _ = reasons(chains, compacts)
        self.assertEqual(got["m2"][0], "after compaction")


if __name__ == "__main__":
    unittest.main()
