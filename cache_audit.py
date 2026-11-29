#!/usr/bin/env python3
"""Find the turns where Claude Code rebuilt its prompt cache, and say why.

A rebuilt turn shows up in the transcript as a big cache_creation_input_tokens
with a small cache_read_input_tokens. This script flags those turns and gives
the most likely reason:

  first turn       nothing was cached yet
  subagent start   a subagent begins with its own prompt, so its own cache
  pause > TTL      the gap since the last call was longer than the cache lifetime
  after compaction a compact_boundary line sits between this call and the last
                   one: /compact or auto-compact replaced the history with a
                   summary, so writing the new prefix is expected, not waste
  prefix changed   no long pause, so something early in the prompt changed
                   (tools, system prompt, CLAUDE.md, an edited earlier message)

Cost units are relative to 1 base input token (Anthropic prompt-caching docs):
5-minute write 1.25, 1-hour write 2, read 0.1 (0.05 on Opus 5.5 / Sonnet 5.5,
pass --read-mult 0.05). Output tokens are not counted here.

Usage: python3 cache_audit.py <dir with .jsonl files> [--read-mult 0.1] [--min 5000] [--no-compact]
"""
import argparse, json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

TTL_SECONDS = {"5m": 300, "1h": 3600}
WRITE_MULT = {"5m": 1.25, "1h": 2.0}


def stamp(d):
    return datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))


def load(root):
    """Return (chains, compacts).

    chains:   one row per API response, grouped by (session, agent)
    compacts: compaction boundaries, {(session, agent): [(time, trigger), ...]}
    """
    seen = set()
    chains = defaultdict(list)
    compacts = defaultdict(list)
    for path in sorted(Path(root).rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("subtype") == "compact_boundary":
                trigger = (d.get("compactMetadata") or {}).get("trigger", "?")
                compacts[(d.get("sessionId"), d.get("agentId") or "main")].append((stamp(d), trigger))
                continue
            if d.get("type") != "assistant":
                continue
            msg = d.get("message") or {}
            u = msg.get("usage")
            if not u:
                continue
            # One response can be written as several lines (one per content block).
            # They all carry the same usage, so count each message id once.
            key = msg.get("id") or d.get("requestId") or d.get("uuid")
            if key in seen:
                continue
            seen.add(key)
            cc = u.get("cache_creation") or {}
            ttl = "1h" if cc.get("ephemeral_1h_input_tokens") else "5m"
            chains[(d.get("sessionId"), d.get("agentId") or "main")].append({
                "at": stamp(d),
                "id": key,
                "read": u.get("cache_read_input_tokens", 0),
                "write": u.get("cache_creation_input_tokens", 0),
                "input": u.get("input_tokens", 0),
                "ttl": ttl,
            })
    for rows in chains.values():
        rows.sort(key=lambda r: r["at"])
    return chains, compacts


def compacted_between(boundaries, start, end):
    """The trigger ("auto"/"manual") of a compaction in (start, end], else None."""
    for at, trigger in boundaries:
        if start < at <= end:
            return trigger
    return None


def audit(chains, read_mult, min_write, compacts=None):
    """Flag rebuilt turns. Pass compacts=None to skip the compaction check (v1 behaviour)."""
    flagged, total, wasted = [], 0.0, 0.0
    compacts = compacts or {}
    for (session, agent), rows in sorted(chains.items()):
        boundaries = compacts.get((session, agent), [])
        prev = None
        for r in rows:
            cost = r["input"] + r["write"] * WRITE_MULT[r["ttl"]] + r["read"] * read_mult
            total += cost
            prompt = r["read"] + r["write"] + r["input"]
            rebuilt = r["write"] >= min_write and r["write"] > r["read"]
            if rebuilt:
                if prev is None:
                    reason = "subagent start" if agent != "main" else "first turn"
                else:
                    gap = (r["at"] - prev["at"]).total_seconds()
                    trigger = compacted_between(boundaries, prev["at"], r["at"])
                    # checked before the pause: after a compaction the prefix is new
                    # whether or not the cache also expired
                    if trigger:
                        reason = f"after compaction ({trigger}, {gap/60:.1f} min after last call)"
                    elif gap > TTL_SECONDS[r["ttl"]]:
                        reason = f"pause > TTL ({gap/60:.1f} min, ttl {r['ttl']})"
                    else:
                        reason = f"prefix changed ({gap/60:.1f} min after last call)"
                avoidable = not reason.startswith(("first turn", "subagent start", "after compaction"))
                # rough price of the rebuild: these tokens were written when they could have been read
                extra = r["write"] * (WRITE_MULT[r["ttl"]] - read_mult) if avoidable else 0.0
                wasted += extra
                flagged.append((session, agent, r["id"], r["write"], reason, extra, avoidable))
            prev = r
    return flagged, total, wasted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--read-mult", type=float, default=0.1)
    ap.add_argument("--min", type=int, default=5000, help="smallest cache write that counts as a rebuild")
    ap.add_argument("--no-compact", action="store_true", help="ignore compaction boundaries (count like v1)")
    a = ap.parse_args()

    chains, compacts = load(a.root)
    n = sum(len(v) for v in chains.values())
    lines = sum(1 for p in Path(a.root).rglob("*.jsonl") for l in p.read_text().splitlines() if '"assistant"' in l)
    flagged, total, wasted = audit(chains, a.read_mult, a.min, None if a.no_compact else compacts)
    print(f"{lines} assistant lines -> {n} API calls (duplicates dropped) in {len(chains)} chains (session x agent)")
    print(f"{'session':8} {'agent':8} {'msg':6} {'written':>8}  reason")
    for s, ag, mid, w, why, extra, avoidable in flagged:
        tail = f"  (+{extra:,.0f} units)" if avoidable else ""
        print(f"{s[:8]:8} {ag[:8]:8} {mid[-6:]:6} {w:8,} {'!' if avoidable else ' '} {why}{tail}")
    print(f"total cost: {total:,.0f} units  |  avoidable rebuilds (!): {wasted:,.0f} units = {wasted/total:.0%}")


if __name__ == "__main__":
    main()
