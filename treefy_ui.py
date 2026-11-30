"""Lazy tree navigation and a responsive curses presentation."""

import curses
import textwrap
import time

from pathlib import Path

from treefy_cli import capacity, details, in_termux
from treefy_fs import Workspace, display, kind
from treefy_storage import human, scan


class Tree:
    def __init__(self, ws, cwd):
        self.ws = ws
        self.go(cwd)

    def go(self, path, focus=None):
        children = self.ws.children(path)
        self.cwd = self.ws.path(path)
        self.open = {self.cwd: children}
        self.query = ""
        self.index = 0
        self.rebuild(focus)

    def rebuild(self, focus=None):
        self.rows = []
        stack = [(p, 0) for p in reversed(self.open[self.cwd])]
        while stack:
            p, depth = stack.pop()
            if self.query.casefold() in p.name.casefold():
                self.rows.append((p, depth))
            stack.extend((c, depth + 1) for c in reversed(self.open.get(p, [])))
        self.index = min(self.index, max(0, len(self.rows) - 1))
        if focus:
            self.index = next(
                (i for i, (p, _) in enumerate(self.rows) if p == focus), self.index
            )

    @property
    def item(self):
        return self.rows[self.index][0] if self.rows else None

    def toggle(self, p):
        if p in self.open:
            del self.open[p]
        else:
            self.open[p] = self.ws.children(p)
        self.rebuild(p)


HELP = [
    ("↑ / ↓  ·  PgUp / PgDn", "Select an entry or page"),
    ("→ / ←", "Expand / collapse; left also selects parent"),
    ("Enter / Backspace", "Open or inspect / go up one directory"),
    ("/  ·  Esc", "Filter loaded names / clear filter"),
    ("s", "Search descendants and jump to a result"),
    ("i  ·  u", "Inspect selection / storage and largest files"),
    ("n  ·  t", "New directory / new file in current directory"),
    ("r  ·  c  ·  m  ·  d", "Rename / copy / move / permanently delete selection"),
    ("g", "Refresh current directory and collapse tree"),
    ("?  ·  q", "Keyboard reference / quit"),
    ("Ctrl-C", "Cancel a scan or operation; quit from main view"),
]


class Explorer:
    def __init__(self, win, ws, cwd, locations=False, note="Ready"):
        self.w = win
        self.ws = ws
        self.tree = Tree(ws, cwd)
        self.note = note
        self.locations = locations
        self.offset = 0
        self.accent = curses.A_BOLD
        self.selected = curses.A_REVERSE
        self.w.keypad(True)
        try:
            curses.curs_set(0)
            if curses.has_colors():
                curses.start_color()
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_CYAN, -1)
                self.accent |= curses.color_pair(1)
        except curses.error:
            pass

    def put(self, y, x, text, style=0, width=None):
        h, w = self.w.getmaxyx()
        if 0 <= y < h and 0 <= x < w:
            try:
                self.w.addnstr(
                    y,
                    x,
                    str(text),
                    max(0, min(w - x - 1, width if width is not None else w)),
                    style,
                )
            except curses.error:
                pass

    def draw(self):
        t = self.tree
        h, w = self.w.getmaxyx()
        self.w.erase()
        self.put(0, 0, "TREEFY", self.accent)
        self.put(0, 9, "/  FILE EXPLORER", curses.A_DIM)
        if self.locations:
            self.put(0, max(26, w - 14), "L: Locations", self.accent)
        self.put(1, 0, display(t.cwd), curses.A_BOLD)
        self.put(2, 0, "─" * (w - 1), curses.A_DIM)
        pane = int(w * 0.60) if w >= 84 else w
        self.put(
            3,
            0,
            "TREE" + (f"   filter: {display(t.query)}" if t.query else ""),
            self.accent,
            pane - 1,
        )
        count = max(1, h - 8)
        self.offset = max(0, min(t.index, max(t.index - count + 1, self.offset)))
        for i, (p, depth) in enumerate(
            t.rows[self.offset : self.offset + count], self.offset
        ):
            try:
                s = self.ws.info(p)
                typ = kind(s)
                marker = ("▾ " if p in t.open else "▸ ") if typ == "directory" else "  "
                line = (
                    "  " * min(depth, 10)
                    + marker
                    + display(p.name)
                    + ("/" if typ == "directory" else "@" if typ == "link" else "")
                )
            except OSError:
                line = "! " + display(p.name) + "  [unavailable]"
            style = self.selected if i == t.index else 0
            self.put(4 + i - self.offset, 0, line.ljust(pane - 2), style, pane - 2)
        if not t.rows:
            self.put(4, 1, "No matches" if t.query else "Empty directory", curses.A_DIM)
        if pane < w:
            self.put(3, pane, "SELECTION", self.accent)
            if t.item:
                try:
                    for i, line in enumerate(details(self.ws, t.item)):
                        self.put(5 + i, pane, line)
                except (OSError, ValueError, OverflowError) as exc:
                    self.put(5, pane, display(exc))
        self.put(h - 3, 0, "─" * (w - 1), curses.A_DIM)
        brief = ""
        if pane == w and t.item and self.note == "Ready":
            try:
                s = self.ws.info(t.item)
                brief = kind(s) + (
                    " · " + human(s.st_size) if kind(s) == "file" else ""
                )
            except OSError:
                brief = "Unavailable"
        self.put(
            h - 2,
            0,
            f"{t.index + 1 if t.rows else 0}/{len(t.rows)}  {brief or self.note}",
        )
        self.put(
            h - 1,
            0,
            "↑↓ select  → expand  Enter open  / filter  ? keys  q quit"
            if w >= 58
            else "↑↓ select  ? keys  q quit",
            self.accent,
        )
        self.w.refresh()

    def prompt(self, title):
        value = ""
        while True:
            self.draw()
            h, w = self.w.getmaxyx()
            for row, text in [
                (h - 2, title + "   [Esc cancels]"),
                (h - 1, "> " + display(value)[-max(1, w - 5) :]),
            ]:
                self.put(row, 0, " " * w)
                self.put(row, 0, text, self.accent)
            self.w.refresh()
            k = self.w.get_wch()
            if k == "\x1b":
                return None
            if k in ("\n", "\r", curses.KEY_ENTER):
                return value
            if k in ("\x7f", "\b", curses.KEY_BACKSPACE):
                value = value[:-1]
            elif isinstance(k, str) and k.isprintable():
                value += k

    def panel(self, title, lines, choose=False):
        i = 0
        while True:
            h, w = self.w.getmaxyx()
            count = max(1, h - 4)
            rows = (
                lines
                if choose
                else [
                    part
                    for line in lines
                    for part in (
                        textwrap.wrap(line, max(1, w - 2), replace_whitespace=False)
                        or [""]
                    )
                ]
            )
            i = min(i, max(0, len(rows) - 1))
            start = (i // count) * count
            self.w.erase()
            self.put(0, 0, title, self.accent)
            for j, text in enumerate(rows[start : start + count], start):
                self.put(
                    2 + j - start, 0, text, self.selected if choose and j == i else 0
                )
            self.put(
                h - 1,
                0,
                "↑↓ scroll   Enter select   Esc back"
                if choose
                else "↑↓ scroll   Enter / Esc back",
                self.accent,
            )
            self.w.refresh()
            key = self.w.get_wch()
            if key in ("q", "\x1b"):
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                return i if choose and lines else True
            if key in (curses.KEY_DOWN, curses.KEY_NPAGE):
                i += count if key == curses.KEY_NPAGE else 1
            if key in (curses.KEY_UP, curses.KEY_PPAGE):
                i = max(0, i - (count if key == curses.KEY_PPAGE else 1))

    def action(self, verb):
        t = self.tree
        dest = None
        recursive = False
        if verb in ("mkdir", "touch"):
            name = self.prompt(
                "New directory path" if verb == "mkdir" else "New file path"
            )
            if not name:
                return
            p = t.cwd / name
        else:
            p = t.item
            if not p:
                return
            if verb != "delete":
                dest = self.prompt(
                    "New name"
                    if verb == "rename"
                    else "Destination (relative to current directory)"
                )
                if not dest:
                    return
                if verb != "rename":
                    dest = t.cwd / dest
            else:
                recursive = kind(self.ws.info(p)) == "directory" and bool(
                    self.ws.children(p)
                )
        a = self.ws.plan(verb, p, dest, recursive)
        if verb in ("delete", "rename", "move"):
            if not self.panel(
                "REVIEW OPERATION",
                [
                    a.describe(),
                    "Permanent deletion has no undo."
                    if verb == "delete"
                    else "Existing destinations will not be replaced.",
                    "Enter continues to confirmation. Esc cancels.",
                ],
            ):
                self.note = "Cancelled; nothing changed."
                return
            if self.prompt(f"Authorize {verb}? Type yes") != "yes":
                self.note = "Cancelled; nothing changed."
                return
        self.ws.execute(a)
        t.go(t.cwd, a.dst or a.src)
        self.note = "Completed: " + a.describe()

    def choose_location(self):
        home = Path.home()
        shared = home / "storage" / "shared"
        places = [("Home folder", home)]
        if in_termux():
            places.insert(0, ("Android shared storage", shared))
        for folder in ("Downloads", "Documents", "Pictures", "Music"):
            path = (shared / ("Download" if folder == "Downloads" else folder)) if in_termux() else home / folder
            if path.is_dir():
                places.append((folder, path))
        choices = [f"{name}  ·  {display(path)}" for name, path in places]
        index = self.panel("STORAGE LOCATIONS", choices + ["Open another folder by path…"], True)
        if index is None:
            return
        if index == len(places):
            value = self.prompt("New storage root (absolute path or ~)")
            if not value:
                return
            path = Path(value).expanduser()
            if not path.is_absolute():
                raise ValueError("Enter an absolute folder path or start with ~")
        else:
            path = places[index][1]
        try:
            fresh = Workspace(path)
            try:
                tree = Tree(fresh, fresh.root)
            except BaseException:
                fresh.close()
                raise
        except OSError as exc:
            if in_termux() and path.is_relative_to(shared):
                raise OSError(f"Cannot open {path}. Run termux-setup-storage and grant Android storage access: {exc}") from exc
            raise
        self.ws.close()
        self.ws, self.tree = fresh, tree
        self.offset = 0

    def task(self, title):
        self.note = title + " · Ctrl-C cancels"
        self.draw()
        last = time.monotonic()

        def tick():
            nonlocal last
            if time.monotonic() - last > 0.25:
                self.draw()
                last = time.monotonic()

        return tick

    def run(self):
        while True:
            t = self.tree
            self.draw()
            k = self.w.get_wch()
            p = t.item
            try:
                if k == "q":
                    return
                if k == curses.KEY_RESIZE:
                    continue
                if k in (
                    curses.KEY_UP,
                    curses.KEY_DOWN,
                    curses.KEY_NPAGE,
                    curses.KEY_PPAGE,
                ):
                    step = (
                        max(1, self.w.getmaxyx()[0] - 8)
                        if k in (curses.KEY_NPAGE, curses.KEY_PPAGE)
                        else 1
                    )
                    t.index = max(
                        0,
                        min(
                            len(t.rows) - 1,
                            t.index
                            + (
                                step
                                if k in (curses.KEY_DOWN, curses.KEY_NPAGE)
                                else -step
                            ),
                        ),
                    )
                elif (
                    k == curses.KEY_RIGHT and p and kind(self.ws.info(p)) == "directory"
                ):
                    if p not in t.open:
                        t.toggle(p)
                    elif t.open[p]:
                        t.rebuild(t.open[p][0])
                elif k == curses.KEY_LEFT and p:
                    if p in t.open:
                        t.toggle(p)
                    elif p.parent != t.cwd:
                        t.rebuild(p.parent)
                elif (
                    k in ("\x7f", "\b", curses.KEY_BACKSPACE) and t.cwd != self.ws.root
                ):
                    t.go(t.cwd.parent, t.cwd)
                elif k in ("\n", "\r", curses.KEY_ENTER) and p:
                    if kind(self.ws.info(p)) == "directory":
                        t.go(p)
                    else:
                        self.panel("ENTRY INFORMATION", details(self.ws, p))
                elif k == "i" and p:
                    self.panel("ENTRY INFORMATION", details(self.ws, p))
                elif k in ("l", "L") and self.locations:
                    self.choose_location()
                elif k == "g":
                    t.go(t.cwd, p)
                elif k in ("/", "\x1b"):
                    query = self.prompt("Filter loaded names") if k == "/" else ""
                    if query is not None:
                        t.query = query
                        t.rebuild(p)
                elif k == "?":
                    self.panel(
                        "KEYBOARD REFERENCE", (["L   Choose storage location"] if self.locations else []) + [key + "   " + text for key, text in HELP]
                    )
                elif k in ("n", "t", "r", "m", "c", "d"):
                    self.action(
                        {
                            "n": "mkdir",
                            "t": "touch",
                            "r": "rename",
                            "m": "move",
                            "c": "copy",
                            "d": "delete",
                        }[k]
                    )
                elif k == "u":
                    tick = self.task("Scanning current directory")
                    volume = capacity(self.ws, t.cwd)
                    r = scan(self.ws, t.cwd, 10, tick)
                    self.panel(
                        "STORAGE SUMMARY",
                        [
                            volume,
                            f"{human(r.bytes)} logical · {r.files} files · {r.dirs} directories",
                            f"Partial: {r.skipped} scan error(s)"
                            if r.skipped
                            else "Scan complete",
                            *map(display, r.examples),
                            "",
                            "LARGEST FILES",
                            *[
                                human(n) + "  " + display(x.relative_to(t.cwd))
                                for n, x in r.largest
                            ],
                        ],
                    )
                elif k == "s":
                    term = self.prompt("Search descendant names")
                    if not term:
                        continue
                    tick = self.task("Searching")
                    hits = []
                    errors = 0

                    def warn(_):
                        nonlocal errors
                        errors += 1

                    for path, _, depth in self.ws.walk(t.cwd, error=warn):
                        tick()
                        if depth and term.casefold() in path.name.casefold():
                            hits.append(path)
                        if len(hits) == 500:
                            break
                    idx = self.panel(
                        f"SEARCH · {len(hits)} matches (cap 500) · {errors} skipped",
                        [display(x.relative_to(t.cwd)) for x in hits] or ["No matches"],
                        bool(hits),
                    )
                    if hits and idx is not None:
                        t.go(hits[idx].parent, hits[idx])
                if k not in ("n", "t", "r", "m", "c", "d"):
                    self.note = "Ready"
            except KeyboardInterrupt:
                self.note = "Interrupted; refresh with g."
            except (OSError, ValueError, OverflowError) as exc:
                self.panel("OPERATION NOT COMPLETED", [display(exc)])
                self.note = "Refresh with g."


def explore(ws, cwd, locations=False, note="Ready"):
    def session(screen):
        explorer = Explorer(screen, ws, cwd, locations, note)
        try:
            explorer.run()
        finally:
            explorer.ws.close()

    try:
        curses.wrapper(session)
    except curses.error as exc:
        raise OSError(
            f"Terminal unavailable (check TERM and terminal dimensions): {exc}"
        ) from exc
