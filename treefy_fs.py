"""Shared workspace boundary, iterative traversal and filesystem operations."""

import ctypes
import errno
import os
import re
import stat
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class Unsafe(OSError):
    pass


def display(value):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in str(value))


def kind(s):
    if stat.S_ISLNK(s.st_mode):
        return "link"
    if getattr(s, "st_file_attributes", 0) & 0x400:
        return "reparse point"
    if stat.S_ISDIR(s.st_mode):
        return "directory"
    if stat.S_ISREG(s.st_mode):
        return "file"
    return "special"


def identity(s):
    return s.st_dev, s.st_ino, stat.S_IFMT(s.st_mode)


def raise_error(exc):
    raise exc


def linux_mounts():
    try:
        with open("/proc/self/mountinfo", "rb") as stream:
            return {
                Path(
                    os.fsdecode(
                        re.sub(
                            rb"\\([0-7]{3})",
                            lambda m: bytes([int(m[1], 8)]),
                            row.split()[4],
                        )
                    )
                )
                for row in stream
            }
    except OSError:
        return set()


@dataclass(frozen=True)
class Action:
    verb: str
    src: Path
    identity: tuple | None
    dst: Path | None = None
    recursive: bool = False

    def describe(self):
        return (
            f"{self.verb} {display(self.src)}"
            + (f" → {display(self.dst)}" if self.dst else "")
            + (" (including contents)" if self.recursive else "")
        )


class Workspace:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve(strict=True)
        self.base = self.root.stat()
        if kind(self.base) != "directory":
            raise NotADirectoryError(str(self.root))
        self.mounts = (
            linux_mounts() if sys.platform.startswith(("linux", "android")) else set()
        )
        self.fd = None
        if os.name == "posix":
            self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if identity(os.fstat(self.fd)) != identity(self.base):
                self.close()
                raise Unsafe("Workspace changed while opening")

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def path(self, value):
        p = Path(value)
        if ".." in p.parts or (p.drive and not p.is_absolute()):
            raise Unsafe("Parent traversal and drive-relative paths are not allowed")
        p = self.root / p
        if not p.is_relative_to(self.root):
            raise Unsafe(f"Outside workspace: {p}")
        if os.name == "nt" and any(
            ":" in part or part.endswith((" ", ".")) or Path(part).is_reserved()
            for part in p.relative_to(self.root).parts
        ):
            raise Unsafe("Reserved Windows path")
        return p

    def boundary(self, p, s):
        if s.st_dev != self.base.st_dev or (
            p != self.root
            and (p in self.mounts or (os.name != "posix" and os.path.ismount(p)))
        ):
            raise Unsafe(f"Filesystem boundary: {p}")

    @contextmanager
    def directory(self, value):
        p = self.path(value)
        current = self.root
        fd = os.dup(self.fd) if self.fd is not None else None
        try:
            for part in p.relative_to(self.root).parts:
                current /= part
                if fd is not None:
                    new = os.open(
                        part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                    )
                    os.close(fd)
                    fd = new
                    s = os.fstat(fd)
                else:
                    s = current.lstat()
                if kind(s) != "directory":
                    raise Unsafe(f"Not a traversable directory: {current}")
                self.boundary(current, s)
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    @contextmanager
    def slot(self, value):
        p = self.path(value)
        if p == self.root:
            raise Unsafe("Operation on workspace root refused")
        with self.directory(p.parent) as fd:
            yield (p.name if fd is not None else p), fd

    def info(self, value):
        p = self.path(value)
        if p == self.root:
            return self.base
        with self.slot(p) as (name, fd):
            s = os.stat(name, dir_fd=fd, follow_symlinks=False)
        self.boundary(p, s)
        return s

    def link_target(self, p):
        with self.slot(p) as (name, fd):
            return os.readlink(name, dir_fd=fd)

    def children(self, p):
        p = self.path(p)
        with self.directory(p) as fd, os.scandir(p if fd is None else fd) as scan:
            return sorted(
                (p / entry.name for entry in scan),
                key=lambda x: (x.name.casefold(), x.name),
            )

    def walk(self, start=".", depth=None, error=raise_error, post=False):
        stack = [(self.path(start), 0, False)]
        while stack:
            p, level, visited = stack.pop()
            try:
                s = self.info(p)
                descend = kind(s) == "directory" and (depth is None or level < depth)
                if not post or visited or not descend:
                    yield p, s, level
                if descend and not visited:
                    if post:
                        stack.append((p, level, True))
                    stack.extend(
                        (child, level + 1, False)
                        for child in reversed(self.children(p))
                    )
            except OSError as exc:
                error(exc)

    def writable(self, p):
        p = self.path(p)
        if p == self.root or self.root.parent == self.root:
            raise Unsafe(
                "Select a narrower workspace; the root itself cannot be changed"
            )
        protected = (
            [
                "/bin",
                "/boot",
                "/dev",
                "/etc",
                "/lib",
                "/lib64",
                "/proc",
                "/run",
                "/sbin",
                "/sys",
                "/usr",
                "/System",
                "/Library",
                "/system",
                "/vendor",
                "/apex",
            ]
            if os.name == "posix"
            else [
                os.environ.get(k)
                for k in (
                    "SystemRoot",
                    "ProgramFiles",
                    "ProgramFiles(x86)",
                    "ProgramData",
                )
            ]
        )
        if os.name == "posix":
            protected.extend(
                [
                    "/private/etc",
                    "/private/var/db",
                    "/var/lib",
                    "/var/db",
                    "/var/log",
                    "/opt",
                    "/Applications",
                ]
            )
            if os.environ.get("TERMUX_VERSION") or "com.termux" in sys.prefix:
                protected.append(sys.prefix)
        for item in filter(None, protected):
            if p.is_relative_to(Path(item)):
                raise Unsafe(f"Protected system location: {p}")
        with self.directory(p.parent):
            pass

    def absent(self, p):
        self.writable(p)
        try:
            self.info(p)
        except FileNotFoundError:
            return
        raise FileExistsError(f"Destination already exists: {p}")

    def plan(self, verb, source, dest=None, recursive=False):
        p = self.path(source)
        if verb in ("mkdir", "touch"):
            self.absent(p)
            return Action(verb, p, None)
        if verb not in ("rename", "move", "copy", "delete"):
            raise ValueError("Unknown operation")
        s = self.info(p)
        if verb != "copy":
            self.writable(p)
        if kind(s) in ("special", "reparse point"):
            raise Unsafe(f"Unsupported entry: {p}")
        if verb == "delete":
            if kind(s) == "directory" and not recursive and self.children(p):
                raise Unsafe("Nonempty directory: recursive deletion requires -r")
            return Action(verb, p, identity(s), recursive=recursive)
        if verb == "rename":
            if not dest or Path(dest).name != str(dest) or dest in (".", ".."):
                raise Unsafe("Rename requires one new filename")
            out = self.path(p.parent / dest)
        else:
            out = self.path(dest)
            try:
                target = self.info(out)
            except FileNotFoundError:
                target = None
            if target and kind(target) == "directory":
                out /= p.name
        if out.is_relative_to(p):
            raise Unsafe("Cannot target the source or its descendants")
        self.absent(out)
        return Action(verb, p, identity(s), out)

    def check(self, p, expected):
        if identity(self.info(p)) != expected:
            raise Unsafe(f"Entry changed: {p}")

    def remove_one(self, p, expected):
        self.writable(p)
        with self.slot(p) as (name, fd):
            s = os.stat(name, dir_fd=fd, follow_symlinks=False)
            self.boundary(p, s)
            if identity(s) != expected or kind(s) in ("special", "reparse point"):
                raise Unsafe(f"Changed or unsupported entry: {p}")
            (os.rmdir if kind(s) == "directory" else os.unlink)(name, dir_fd=fd)

    def execute(self, a):
        if a.verb in ("touch", "mkdir"):
            self.absent(a.src)
            with self.slot(a.src) as (n, fd):
                if a.verb == "mkdir":
                    os.mkdir(n, 0o700, dir_fd=fd)
                else:
                    os.close(
                        os.open(
                            n, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd
                        )
                    )
            return
        self.check(a.src, a.identity)
        if a.dst:
            self.absent(a.dst)
        if a.verb == "copy":
            self.copy_tree(a)
            return
        self.writable(a.src)
        if a.verb in ("move", "rename"):
            with self.slot(a.src) as (src, sf), self.slot(a.dst) as (dst, df):
                rename_exclusive(src, sf, dst, df)
            return
        if a.verb != "delete":
            raise Unsafe("Unsupported action")
        removed = 0
        depth = None if a.recursive else 0
        for p, s, _ in self.walk(a.src, depth):
            self.writable(p)
            if kind(s) in ("special", "reparse point"):
                raise Unsafe(f"Unsupported entry: {p}")
        self.check(a.src, a.identity)
        try:
            for p, s, _ in self.walk(a.src, depth, post=True):
                self.remove_one(p, identity(s))
                removed += 1
        except (OSError, KeyboardInterrupt) as exc:
            raise Unsafe(
                f"Deletion stopped; {removed} entries removed. Inspect {a.src}: {exc or 'interrupted'}"
            ) from exc

    def copy_tree(self, a):
        created = []
        try:
            for p, s, _ in self.walk(a.src):
                dest = a.dst / p.relative_to(a.src)
                self.writable(dest)
                with self.slot(dest) as (name, fd):
                    if kind(s) == "file":
                        with self.slot(p) as (src, sf):
                            flags = (
                                os.O_RDONLY
                                | getattr(os, "O_NOFOLLOW", 0)
                                | getattr(os, "O_NONBLOCK", 0)
                                | getattr(os, "O_BINARY", 0)
                            )
                            with os.fdopen(os.open(src, flags, dir_fd=sf), "rb") as inp:
                                if identity(os.fstat(inp.fileno())) != identity(s):
                                    raise Unsafe(f"Source changed: {p}")
                                flags = (
                                    os.O_WRONLY
                                    | os.O_CREAT
                                    | os.O_EXCL
                                    | getattr(os, "O_BINARY", 0)
                                )
                                with os.fdopen(
                                    os.open(name, flags, 0o600, dir_fd=fd), "wb"
                                ) as out:
                                    created.append(
                                        (dest, identity(os.fstat(out.fileno())))
                                    )
                                    copy_bytes(inp, out)
                                    now = os.fstat(inp.fileno())
                                    if (s.st_size, s.st_mtime_ns) != (
                                        now.st_size,
                                        now.st_mtime_ns,
                                    ):
                                        raise Unsafe(f"Source changed during copy: {p}")
                    else:
                        if kind(s) == "directory":
                            os.mkdir(name, 0o700, dir_fd=fd)
                        elif kind(s) == "link" and os.name == "posix":
                            os.symlink(self.link_target(p), name, dir_fd=fd)
                        else:
                            raise Unsafe(f"Cannot copy {kind(s)}: {p}")
                        created.append(
                            (
                                dest,
                                identity(
                                    os.stat(name, dir_fd=fd, follow_symlinks=False)
                                ),
                            )
                        )
        except (OSError, KeyboardInterrupt) as exc:
            leftovers = 0
            for p, expected in reversed(created):
                try:
                    self.remove_one(p, expected)
                except FileNotFoundError:
                    continue
                except OSError:
                    leftovers += 1
            if leftovers:
                raise Unsafe(
                    f"Copy stopped; {leftovers} partial entries need inspection at {a.dst}"
                ) from exc
            raise


def copy_bytes(src, dest):
    while chunk := src.read(256 * 1024):
        dest.write(chunk)


def rename_exclusive(src, sf, dst, df):
    if os.name == "nt":
        os.rename(src, dst)
        return
    name, flag = ("renameatx_np", 4) if sys.platform == "darwin" else ("renameat2", 1)
    libc = ctypes.CDLL(None, use_errno=True)
    fn = getattr(libc, name, None)
    args = (sf, os.fsencode(src), df, os.fsencode(dst), flag)
    if fn is not None:
        result = fn(*args)
    elif hasattr(sys, "getandroidapilevel") or sys.platform == "android":
        # Some Android libc versions omit the wrapper even when the kernel supports it.
        abi = os.uname().machine, ctypes.sizeof(ctypes.c_void_p)
        number = {
            ("aarch64", 8): 276,
            ("armv7l", 4): 382,
            ("x86_64", 8): 316,
            ("i686", 4): 353,
        }.get(abi)
        if number is None:
            raise Unsafe("No verified exclusive rename primitive for this Android ABI")
        result = libc.syscall(ctypes.c_long(number), *args)
    else:
        raise Unsafe(
            "Atomic no-replace rename unavailable. Copy, verify, then delete instead."
        )
    if result != 0:
        code = ctypes.get_errno()
        if code == errno.EXDEV:
            raise Unsafe(
                "Cross-device move refused. Copy, verify, then delete instead."
            )
        raise OSError(code, os.strerror(code), dst)
