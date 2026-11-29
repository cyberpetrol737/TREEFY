"""Logical file sizes, distinct from allocated volume capacity."""

import heapq
import os
import shutil
from dataclasses import dataclass, field

from treefy_fs import kind


def human(n):
    v = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if v < 1024 or unit == "PiB":
            return f"{int(v)} B" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024


@dataclass
class Summary:
    bytes: int = 0
    files: int = 0
    dirs: int = 0
    skipped: int = 0
    examples: list = field(default_factory=list)
    largest: list = field(default_factory=list)

    def error(self, exc):
        self.skipped += 1
        if len(self.examples) < 5:
            self.examples.append(str(exc))


def scan(ws, start, limit=0, tick=lambda: None):
    result = Summary()
    for p, s, _ in ws.walk(start, error=result.error):
        tick()
        if kind(s) == "directory":
            result.dirs += 1
        elif kind(s) == "file":
            result.files += 1
            result.bytes += s.st_size
            if limit:
                item = (s.st_size, p)
                if len(result.largest) < limit:
                    heapq.heappush(result.largest, item)
                elif item > result.largest[0]:
                    heapq.heapreplace(result.largest, item)
    result.largest.sort(reverse=True)
    return result


def disk(ws, start):
    p = ws.path(start)
    if kind(ws.info(p)) != "directory":
        p = p.parent
    with ws.directory(p) as fd:
        if fd is not None:
            s = os.fstatvfs(fd)
            return (
                s.f_blocks * s.f_frsize,
                (s.f_blocks - s.f_bfree) * s.f_frsize,
                s.f_bavail * s.f_frsize,
            )
        return tuple(shutil.disk_usage(p))
