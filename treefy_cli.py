"""Treefy command dispatch; paths are always interpreted by Workspace."""

import argparse
import os
from pathlib import Path
import stat
import sys
from datetime import datetime

from treefy_fs import Workspace, display, kind
from treefy_storage import disk, human, scan


def natural(value):
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return n


def in_termux():
    return bool(os.environ.get("TERMUX_VERSION") or "com.termux" in sys.prefix)


def personal_storage():
    home = Path.home()
    if in_termux():
        shared = home / "storage" / "shared"
        try:
            with os.scandir(shared) as entries:
                next(entries, None)
            return shared, "Android shared storage"
        except OSError:
            return home, "Phone storage unavailable: run termux-setup-storage, grant access, then press L."
    return home, "Home folder"


def grammar():
    parser = argparse.ArgumentParser(
        prog="treefy", description="Explore and manage a bounded filesystem workspace."
    )
    parser.add_argument(
        "--root",
        metavar="DIR",
        help="lock browsing to DIR (default: personal storage for the explorer; current directory for commands)",
    )
    subs = parser.add_subparsers(dest="command", metavar="COMMAND")
    desc = {
        "tree": "Print a directory tree",
        "ls": "List immediate entries",
        "pwd": "Print workspace path",
        "cd": "Open the explorer at DIR",
        "search": "Find names containing text",
        "info": "Inspect an entry without following links",
        "size": "Sum regular-file bytes",
        "storage": "Show capacity and logical usage",
        "large": "Rank files by size",
        "mkdir": "Create a new directory",
        "touch": "Create a new empty file",
        "copy": "Copy without replacing",
        "move": "Move without replacing",
        "rename": "Change the name in place",
        "delete": "Permanently remove an entry",
        "help": "Show command help",
    }
    parsers = {k: subs.add_parser(k, help=v, description=v) for k, v in desc.items()}
    for cmd in ("tree", "ls", "size", "storage", "large", "search"):
        if cmd == "search":
            parsers[cmd].add_argument("text")
        parsers[cmd].add_argument("path", nargs="?", default=".")
    for cmd in ("cd", "info", "mkdir", "touch", "delete", "copy", "move", "rename"):
        parsers[cmd].add_argument("path")
    parsers["tree"].add_argument(
        "-d", "--depth", type=natural, default=3, help="maximum depth (default 3)"
    )
    parsers["large"].add_argument("--limit", type=natural, default=10)
    for cmd in ("copy", "move", "rename"):
        parsers[cmd].add_argument(
            "dest", metavar="NEW_NAME" if cmd == "rename" else "DEST"
        )
    for cmd in ("move", "rename", "delete"):
        parsers[cmd].add_argument(
            "--yes",
            action="store_true",
            help="authorize this exact operation without a prompt",
        )
    parsers["delete"].add_argument("-r", "--recursive", action="store_true")
    parsers["help"].add_argument("topic", nargs="?", choices=list(desc))
    return parser, parsers


def details(ws, p):
    s = ws.info(p)
    lines = [
        ("Path", display(ws.path(p))),
        ("Type", kind(s)),
        ("Mode", stat.filemode(s.st_mode)),
        (
            "Modified",
            datetime.fromtimestamp(s.st_mtime)
            .astimezone()
            .isoformat(timespec="seconds"),
        ),
    ]
    if kind(s) != "directory":
        lines.append(("Entry size", f"{s.st_size:,} bytes"))
    if kind(s) == "link":
        lines.append(("Target", display(ws.link_target(p))))
    return [f"{label}: {value}" for label, value in lines]


def capacity(ws, p):
    total, used, available = disk(ws, p)
    return f"Volume: {human(total)} total  |  {human(used)} used  |  {human(available)} available"


def label(p, s):
    return display(p.name) + {"directory": "/", "link": "@"}.get(kind(s), "")


def main(argv=None):
    parser, parsers = grammar()
    a = parser.parse_args(argv)
    cmd = a.command
    if cmd == "help":
        (parsers[a.topic] if a.topic else parser).print_help()
        return 0
    try:
        personal = cmd is None and a.root is None
        root, note = personal_storage() if personal else (a.root or ".", "Ready")
        with Workspace(root) as ws:
            p = ws.path(getattr(a, "path", "."))
            if cmd in (None, "cd"):
                if not sys.stdin.isatty() or not sys.stdout.isatty():
                    raise OSError(
                        "Explorer requires a terminal. Use treefy tree or treefy help for direct commands."
                    )
                try:
                    from treefy_ui import explore
                except ImportError as exc:
                    raise OSError(
                        "Curses unavailable. On Windows install the tui extra; direct commands need no curses."
                    ) from exc
                explore(ws, p, locations=personal, note=note)
            elif cmd == "pwd":
                print(display(ws.root))
            elif cmd == "info":
                print(*details(ws, p), sep="\n")
            elif cmd in ("tree", "search", "ls"):
                partial = False

                def warn(exc):
                    nonlocal partial
                    partial = True
                    print("skipped:", display(exc), file=sys.stderr)

                if cmd == "tree":
                    stack = [(p, "", "", 0)]
                    while stack:
                        item, prefix, branch, level = stack.pop()
                        try:
                            s = ws.info(item)
                            print(prefix + branch + label(item, s))
                            if level < a.depth and kind(s) == "directory":
                                children = ws.children(item)
                                stem = prefix + (
                                    "    "
                                    if branch == "└── "
                                    else "│   "
                                    if branch
                                    else ""
                                )
                                stack.extend(
                                    (
                                        child,
                                        stem,
                                        "└── " if i == 0 else "├── ",
                                        level + 1,
                                    )
                                    for i, child in enumerate(reversed(children))
                                )
                        except OSError as exc:
                            warn(exc)
                    return int(partial)
                if cmd == "ls":
                    with ws.directory(p):
                        pass
                depth = 1 if cmd == "ls" else None
                for item, s, level in ws.walk(p, depth, error=warn):
                    if cmd == "ls" and level:
                        print(
                            f"{human(s.st_size) if kind(s) == 'file' else '—':>10}  {label(item, s)}"
                        )
                    elif (
                        cmd == "search"
                        and level
                        and a.text.casefold() in item.name.casefold()
                    ):
                        print(display(item.relative_to(ws.root)))
                return int(partial)
            elif cmd in ("size", "storage", "large"):
                if cmd == "storage":
                    print(capacity(ws, p))
                r = scan(ws, p, a.limit if cmd == "large" else 0)
                if cmd == "large":
                    for n, item in r.largest:
                        print(f"{human(n):>10}  {display(item.relative_to(ws.root))}")
                else:
                    print(
                        f"{r.bytes} bytes ({human(r.bytes)})  |  {r.files} files, {r.dirs} directories"
                        + ("  [partial]" if r.skipped else "")
                    )
                if r.skipped:
                    print(
                        f"Incomplete scan: {r.skipped} error(s).",
                        *map(display, r.examples),
                        sep="\n",
                        file=sys.stderr,
                    )
                    return 1
            else:
                action = ws.plan(
                    cmd, p, getattr(a, "dest", None), getattr(a, "recursive", False)
                )
                if cmd in ("move", "rename", "delete") and not a.yes:
                    if not sys.stdin.isatty():
                        raise OSError(
                            "Confirmation needs a terminal; inspect the arguments and supply --yes to authorize."
                        )
                    print(
                        f"{action.describe()}? Type yes: ",
                        end="",
                        flush=True,
                        file=sys.stderr,
                    )
                    if sys.stdin.readline().rstrip("\r\n") != "yes":
                        print("Cancelled; nothing changed.", file=sys.stderr)
                        return 1
                ws.execute(action)
                print(action.describe())
        return 0
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 1
    except (OSError, ValueError, OverflowError) as exc:
        print("treefy:", display(exc), file=sys.stderr)
        return 1
