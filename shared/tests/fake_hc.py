#!/usr/bin/env python3
"""A stand-in for herdr-core's `hc`, enough for hd_dispatch.py's tests.

State is $FAKE_HC (a JSON file): {"terminals": {name: {address, state, status, turn, screen, labels,
foreground, cwd, argv, parent, die_with_parent, notify}}, "calls": [[arg, ...], ...]}. Calls are appended to "calls" except a `send`
whose `--if` condition fails (exit 10, status_mismatch). Only idle/working conditions are accepted;
other values fail with exit 2 before recording the call. `keys` submits text when it reaches `enter`;
`read` returns the terminal's configured "screen"; `attach --observe`
prints its "styled" screen (else "screen"). `send` to a
live terminal answers {"started": true} unless the terminal has "refuse": true; `run --bg` adds a
live terminal. A terminal's "on_send" ({"status": ..., "turn": +1, "write": [path, text]}) is applied
when it is sent a message, to play a helper that answers.
"""
import json
import os
import sys
from pathlib import Path

STATE = Path(os.environ["FAKE_HC"])


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {"terminals": {}, "calls": []}


def find(st, ref):
    for name, t in st["terminals"].items():
        if ref in (name, t.get("address")):
            return name, t
    return None, None


def send(t, text):
    t.setdefault("sent", []).append(text)
    act = t.get("on_send") or {}
    if "status" in act:
        t["status"] = act["status"]
    t["turn"] = t.get("turn", 0) + act.get("turn", 0)
    if act.get("write"):
        Path(act["write"][0]).write_text(act["write"][1])


def main(argv):
    st = load()
    st.setdefault("calls", []).append(argv)
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    cmd, rest = args[0], args[1:]
    reply, code = None, 0
    if cmd == "get":
        name, t = find(st, rest[0])
        if t is None:
            reply = {"error": "not found"}
        else:
            reply = {"name": name, "address": t.get("address"), "state": t.get("state", "live"),
                     "status": {"state": t.get("status", "idle"), "app": t.get("app", "codex")},
                     "status_ms": t.get("status_ms"),
                     "turn": t.get("turn", 0), "labels": t.get("labels", {}),
                     "parent": t.get("parent"), "die_with_parent": t.get("die_with_parent", True),
                     "notify": t.get("notify", True), "argv": t.get("argv", ["codex"]),
                     "foreground": {"argv": t.get("argv", ["codex"]), "cwd": t.get("cwd")}}
    elif cmd == "ls":
        reply = {"terminals": [{"name": n, "address": t.get("address"), "state": t.get("state", "live"),
                                "agent": t.get("app", "codex"), "status": t.get("status", "idle"),
                                "parent": t.get("parent"), "labels": t.get("labels", {}),
                                "die_with_parent": t.get("die_with_parent", True)}
                               for n, t in st["terminals"].items()]}
    elif cmd == "attach":
        # --observe: the screen with its colors ("styled", else the plain screen), then the stream ends.
        _, t = find(st, rest[-1])
        sys.stdout.write((t or {}).get("styled", (t or {}).get("screen", "")))
        sys.stdout.flush()
    elif cmd == "read":
        _, t = find(st, rest[0])
        sys.stdout.write((t or {}).get("screen", ""))
    elif cmd == "send":
        condition = None
        if "--if" in rest:
            index = rest.index("--if")
            condition = rest[index + 1]
            if condition not in ("idle", "working"):
                print(f"error: invalid value '{condition}' for '--if <STATUS>' "
                      "[possible values: idle, working]", file=sys.stderr)
                return 2
            rest = rest[:index] + rest[index + 2:]
        _, t = find(st, rest[0])
        ok = bool(t) and t.get("state", "live") == "live" and not t.get("refuse")
        if condition is not None and t and t.get("status", "idle") != condition:
            st["calls"].pop()
            reply, code = {"error": "status_mismatch"}, 10
        else:
            if ok:
                send(t, rest[1] if len(rest) > 1 else "")
            reply = {"started": ok}
    elif cmd == "keys":
        _, t = find(st, rest[0])
        ok = bool(t) and t.get("state", "live") == "live" and not t.get("refuse")
        if ok:
            text = t.get("key_draft", "")
            for key in rest[1:]:
                if key == "enter":
                    send(t, text)
                    text = ""
                else:
                    text += " " if key == "space" else key
            t["key_draft"] = text
        reply, code = {"ok": ok}, 0 if ok else 3
    elif cmd == "interrupt":
        _, t = find(st, rest[0])
        if t:
            t["status"] = "idle"
        reply = {"ok": bool(t)} if t else {"error": "not found"}
    elif cmd == "kill":
        name, t = find(st, rest[0])
        if t:
            t["state"] = "finished"
            parents = {name, t.get("address")} - {None}
            while parents:
                children = set()
                for child_name, child in st["terminals"].items():
                    if (child.get("parent") in parents and child.get("state", "live") == "live"
                            and child.get("die_with_parent", True)):
                        child["state"] = "finished"
                        children.update((child_name, child.get("address")))
                parents = children - {None}
    elif cmd == "rm":
        name, _ = find(st, rest[0])
        st["terminals"].pop(name, None)
    elif cmd == "label":
        _, t = find(st, rest[0])
        if t:
            for kv in rest[1:]:
                k, _, v = kv.partition("=")
                if v:
                    t.setdefault("labels", {})[k] = v
                else:
                    t.setdefault("labels", {}).pop(k, None)
    elif cmd == "run":
        name = rest[rest.index("--name") + 1]
        cwd = rest[rest.index("--cwd") + 1] if "--cwd" in rest else None
        labels = dict(rest[i + 1].split("=", 1) for i, a in enumerate(rest) if a == "--label")
        addr = f"t{100 + len(st['terminals'])}"
        if "--" in rest:  # a command line: its last word is the prompt it starts on
            argv = rest[rest.index("--") + 1:]
            sent = argv[-1:]
        else:
            pos = [a for i, a in enumerate(rest) if not a.startswith("--") and (i == 0 or rest[i - 1] not in
                   ("--name", "--cwd", "--label", "--template", "--parent")) and a != "--bg"]
            argv, sent = pos[:1], pos[1:]
        st["terminals"][name] = {"address": addr, "state": "live", "status": "working", "turn": 1,
                                 "labels": labels, "cwd": cwd, "argv": argv, "sent": sent,
                                 "notify": "--no-notify" not in rest,
                                 "die_with_parent": "--outlive-parent" not in rest,
                                 "parent": rest[rest.index("--parent") + 1] if "--parent" in rest else None}
        reply = {"address": addr, "name": name, "first_message": {"sent": True}}
    elif cmd == "wait":
        pass
    else:
        reply = {"error": f"fake hc: no {cmd}"}
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    if reply is not None and (as_json or cmd in ("run",)):
        print(json.dumps(reply, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
