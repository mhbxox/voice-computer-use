"""Phase-0 probes: AT-SPI visibility of target apps + layer-shell support."""
import subprocess, sys, time
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

def count_nodes(obj, limit=4000):
    n = 0; stack = [obj]
    while stack and n < limit:
        o = stack.pop(); n += 1
        try:
            for i in range(o.get_child_count()):
                stack.append(o.get_child_at_index(i))
        except Exception:
            pass
    return n

def main():
    targets = sys.argv[1:] or ["brave", "telegram", "opencode", "obsidian", "code"]
    desktop = Atspi.get_desktop(0)
    print(f"desktop apps: {desktop.get_child_count()}")
    for ai in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(ai)
        name = (app.get_name() or "").lower()
        if not any(t in name for t in targets):
            continue
        print(f"\nAPP {name} ({app.get_name()}) children={app.get_child_count()}")
        for wi in range(app.get_child_count()):
            w = app.get_child_at_index(wi)
            try:
                wname = w.get_name() or ""
                role = w.get_role_name() or ""
            except Exception as e:
                wname, role = f"<err {e}>", ""
            nodes = count_nodes(w)
            # sample first interactive descendants
            samples = []
            stack = [w]
            while stack and len(samples) < 6:
                o = stack.pop()
                try:
                    r = o.get_role_name() or ""
                    nm = o.get_name() or ""
                    if r in ("push button", "entry", "link", "text", "password text") and nm:
                        samples.append(f"{r}:{nm[:40]}")
                    for i in range(o.get_child_count()):
                        stack.append(o.get_child_at_index(i))
                except Exception:
                    pass
            print(f"  win role={role} name={wname[:60]!r} nodes={nodes}")
            for s in samples: print(f"    - {s}")

if __name__ == "__main__":
    main()
