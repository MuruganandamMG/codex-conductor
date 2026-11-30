"""Synthetic child; reads only the fixture environment and writes inside the test directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def main():
    mode, *args = sys.argv[1:]
    if mode == "echo":
        print(json.dumps([args, sys.stdin.buffer.read().decode("utf-8"), os.getcwd()]))
    elif mode == "noise":
        payload = b"x" * (1024 * 1024)
        writer = threading.Thread(target=sys.stderr.buffer.write, args=(payload,))
        writer.start()
        sys.stdout.buffer.write(payload)
        writer.join()
    elif mode == "nonzero":
        return 17
    elif mode == "sleep":
        time.sleep(90)
    elif mode == "blocked-stdin":
        sys.stdout.buffer.write(b"out" * 32768)
        sys.stderr.buffer.write(b"err" * 32768)
        sys.stderr.buffer.flush()
        Path("ready").touch()
        time.sleep(90)
    elif mode == "tree":
        if args[0] in {"parent", "exiting-parent"}:
            subprocess.Popen([sys.executable, __file__, "tree", "child"])
        elif args == ["child"]:
            subprocess.Popen([sys.executable, __file__, "tree", "grandchild"])
        Path(args[0]).write_text(str(os.getpid()), encoding="ascii")
        if args == ["exiting-parent"]:
            while not Path("exit").exists():
                time.sleep(0.01)
            return 0
        time.sleep(90)


if __name__ == "__main__":
    sys.exit(main())
