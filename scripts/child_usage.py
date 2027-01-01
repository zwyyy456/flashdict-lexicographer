"""Optional, read-only Codex accounting. Keep only thread IDs and cumulative counters."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3


def _last_usage(path, expected):
    # Distinct turns already accumulate in total_token_usage. Never sum snapshots.
    with path.open("rb") as handle:
        end = handle.seek(0, 2)
        tail = b""
        while end:
            start = max(0, end - 65536)
            handle.seek(start)
            lines = (handle.read(end - start) + tail).split(b"\n")
            tail = lines.pop(0) if start else b""
            end = start
            for line in reversed(lines):
                if b'"token_count"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                payload = event.get("payload") or {}
                if event.get("type") != "event_msg" or payload.get("type") != "token_count":
                    continue
                data = (payload.get("info") or {}).get("total_token_usage")
                if not data:
                    continue
                keys = ("input_tokens", "cached_input_tokens", "output_tokens")
                if (all(type(data.get(k)) is int and data[k] >= 0 for k in keys)
                        and data["cached_input_tokens"] <= data["input_tokens"]
                        and data["input_tokens"] + data["output_tokens"] == expected):
                    return {k: data[k] for k in keys}
                break
    return None


def children(folder, parent):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    db = home / "state_5.sqlite"
    if not db.is_file():
        return []
    try:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as con:
            rows = con.execute("""
                SELECT c.id, c.rollout_path, c.tokens_used FROM threads p
                JOIN thread_spawn_edges e ON e.parent_thread_id=p.id
                JOIN threads c ON c.id=e.child_thread_id
                WHERE p.source='exec' AND p.cwd=? AND (? IS NULL OR p.id=?)
            """, (str(folder.resolve()), parent, parent)).fetchall()
    except sqlite3.Error:
        return []
    result = []
    for child, path, expected in rows:
        counts = None
        try:
            file = Path(path).resolve()
            if file.is_relative_to(home) and file.suffix == ".jsonl" and file.is_file():
                counts = _last_usage(file, expected)
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            pass
        result.append(dict(id=child, usage=counts))
    return result
