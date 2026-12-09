"""A fake herdr-app: `ls` prints the layout in $FAKE_HERDR (none: the app cannot be read); `do space.close` and
`do tab.close` remove that space or tab and log the call there."""
import json
import os
import sys
from pathlib import Path

path = Path(os.environ.get("FAKE_HERDR") or "/nonexistent")
if not path.exists():
    sys.exit(1)
data = json.loads(path.read_text())
if sys.argv[1:2] == ["ls"]:
    print(json.dumps({"spaces": data["spaces"]}))
elif sys.argv[1:2] == ["do"]:
    command, args = sys.argv[2], json.loads(sys.argv[3])
    data.setdefault("done", []).append([command, args])
    if command == "space.close":
        data["spaces"] = [space for space in data["spaces"] if space["id"] != args["id"]]
    elif command == "tab.close":
        for space in data["spaces"]:
            space["tabs"] = [tab for tab in space["tabs"] if tab["id"] != args["id"]]
    path.write_text(json.dumps(data))
