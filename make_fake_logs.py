#!/usr/bin/env python3
"""Write fake Claude Code transcript files (JSONL) for the cache_audit exercise.

Everything here is made up. The shape copies the fields cache_audit.py reads from
real ~/.claude/projects/<project>/<session>.jsonl files:
type, timestamp, sessionId, isSidechain, agentId, message.id, message.usage,
and for compaction boundaries subtype and compactMetadata.trigger.

Usage: python3 make_fake_logs.py <out_dir>
"""
import json, sys
from datetime import datetime, timedelta
from pathlib import Path

T0 = datetime(2026, 1, 5, 9, 0, 0)


def turn(session, at, msg_id, read, write, ttl="5m", agent=None, inp=3, out=200):
    usage = {
        "input_tokens": inp,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": write,
        "cache_creation": {
            "ephemeral_5m_input_tokens": write if ttl == "5m" else 0,
            "ephemeral_1h_input_tokens": write if ttl == "1h" else 0,
        },
        "output_tokens": out,
    }
    return {
        "type": "assistant",
        "timestamp": (T0 + at).isoformat() + "Z",
        "sessionId": session,
        "isSidechain": agent is not None,
        **({"agentId": agent} if agent else {}),
        "message": {"id": msg_id, "role": "assistant", "usage": usage},
    }


def compact(session, at, trigger="auto", pre=0, post=0):
    """The line Claude Code writes when /compact or auto-compact replaces the history."""
    return {
        "type": "system",
        "subtype": "compact_boundary",
        "timestamp": (T0 + at).isoformat() + "Z",
        "sessionId": session,
        "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": post},
    }


def m(minutes, seconds=0):
    return timedelta(minutes=minutes, seconds=seconds)


def main(out):
    out = Path(out)
    (out / "sess-a" / "subagents").mkdir(parents=True, exist_ok=True)

    # Session A: 5-minute cache, one long pause, two subagents, one prefix change.
    a = [
        turn("sess-a", m(0), "a1", read=0, write=20000),           # first turn
        turn("sess-a", m(1), "a2", read=20000, write=1500),
        turn("sess-a", m(1), "a2", read=20000, write=1500),        # same response logged twice
        turn("sess-a", m(2), "a3", read=21500, write=800),
        turn("sess-a", m(9, 30), "a4", read=0, write=23000),       # 7.5 min pause > 5 min
        turn("sess-a", m(10), "a5", read=23000, write=600),
        turn("sess-a", m(12), "a6", read=23600, write=400),
        turn("sess-a", m(13), "a7", read=4000, write=20500),       # no pause, prefix changed
        turn("sess-a", m(14), "a8", read=24500, write=300),
    ]
    sub1 = [
        turn("sess-a", m(10, 30), "s1a", read=0, write=15000, agent="sub1"),
        turn("sess-a", m(11), "s1b", read=15000, write=2000, agent="sub1"),
    ]
    sub2 = [
        turn("sess-a", m(11, 30), "s2a", read=0, write=15000, agent="sub2"),
    ]

    # Session B: 1-hour cache. A 20-minute pause is fine, a 65-minute one is not.
    b = [
        turn("sess-b", m(0), "b1", read=0, write=30000, ttl="1h"),
        turn("sess-b", m(20), "b2", read=30000, write=500, ttl="1h"),
        turn("sess-b", m(85), "b3", read=0, write=30600, ttl="1h"),
    ]

    # Session C: 1-hour cache, a long conversation that auto-compacts, then a
    # manual /compact after a 70-minute pause.
    c = [
        turn("sess-c", m(0), "c1", read=0, write=150000, ttl="1h"),
        turn("sess-c", m(2), "c2", read=150000, write=2000, ttl="1h"),
        compact("sess-c", m(3), "auto", pre=152000, post=30000),
        turn("sess-c", m(3, 10), "c3", read=0, write=30000, ttl="1h"),   # new prefix: expected
        turn("sess-c", m(5), "c4", read=30000, write=500, ttl="1h"),
        compact("sess-c", m(75), "manual", pre=30500, post=12000),
        turn("sess-c", m(76), "c5", read=0, write=12000, ttl="1h"),      # 71 min, but compacted
    ]

    files = {
        out / "sess-a.jsonl": a,
        out / "sess-a" / "subagents" / "agent-sub1.jsonl": sub1,
        out / "sess-a" / "subagents" / "agent-sub2.jsonl": sub2,
        out / "sess-b.jsonl": b,
        out / "sess-c.jsonl": c,
    }
    for path, rows in files.items():
        # a user line in between, like real transcripts have
        lines = [json.dumps({"type": "user", "sessionId": rows[0]["sessionId"]})]
        lines += [json.dumps(r) for r in rows]
        path.write_text("\n".join(lines) + "\n")
        n = sum(r["type"] == "assistant" for r in rows)
        print(f"wrote {path.relative_to(out)} ({n} assistant lines)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "fake_logs")
