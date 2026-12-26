#!/usr/bin/env python3
"""Verify audit logs: valid JSONL, no leaked secrets/passwords."""
import json, re, sys
from pathlib import Path

log_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "logs")
files = sorted(log_dir.glob("audit-*.jsonl"))
if not files:
    print("no audit logs found"); raise SystemExit(1)
bad = 0; total = 0
for f in files:
    for i, line in enumerate(f.read_text().splitlines(), 1):
        if not line.strip(): continue
        total += 1
        try: rec = json.loads(line)
        except Exception: print(f"{f}:{i} INVALID JSON"); bad += 1; continue
        blob = json.dumps(rec, ensure_ascii=False)
        if re.search(r"(password|secret123|api[_-]?key\s*[:=]\s*\S{8,})", blob, re.I) and "[REDACTED]" not in blob:
            print(f"{f}:{i} POSSIBLE SECRET LEAK"); bad += 1
print(f"checked {total} records in {len(files)} files, problems: {bad}")
raise SystemExit(1 if bad else 0)
