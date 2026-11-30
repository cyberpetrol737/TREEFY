import contextlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from treefy_cli import main
from treefy_fs import Unsafe, Workspace, display
from treefy_storage import disk, scan


class ToolkitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "work"
        self.root.mkdir()
        self.ws = Workspace(self.root)
        self.addCleanup(self.ws.close)

    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main(["--root", str(self.root), *args])
        return status, out.getvalue(), err.getvalue()

    def run_action(self, *args, **kwargs):
        self.ws.execute(self.ws.plan(*args, **kwargs))

    def test_empty_and_depth(self):
        self.assertEqual(self.command("ls"), (0, "", ""))
        self.assertEqual(scan(self.ws, ".").bytes, 0)
        (self.root / "entry").touch()
        self.assertNotIn("entry", self.command("tree", "-d", "0")[1])
        self.assertIn("entry", self.command("tree", "-d", "1")[1])

    def test_wide_directory_and_bounded_ranking(self):
        for i in range(1100):
            (self.root / str(i)).write_bytes(b"x" * (i % 9))
        summary = scan(self.ws, ".", 3)
        self.assertEqual((summary.files, len(summary.largest)), (1100, 3))
        self.assertTrue(all(n == 8 for n, _ in summary.largest))
        self.assertEqual(summary.bytes, sum(i % 9 for i in range(1100)))

    def test_iterative_deep_tree(self):
        p = self.root
        for _ in range(120):
            p /= "x"
            p.mkdir()
        (p / "leaf").write_bytes(b"end")
        previous = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(90)
            r = scan(self.ws, ".")
        finally:
            sys.setrecursionlimit(previous)
        self.assertEqual((r.dirs, r.bytes, r.skipped), (121, 3, 0))

    def test_create_copy_move_rename_delete(self):
        def ok(*args):
            self.assertEqual(self.command(*args)[0], 0, args)

        ok("mkdir", "Backup")
        ok("touch", "notes 你好.txt")
        (self.root / "notes 你好.txt").write_text("real bytes", encoding="utf8")
        ok("copy", "notes 你好.txt", "Backup")
        ok("rename", "Backup/notes 你好.txt", "new name", "--yes")
        ok("move", "Backup/new name", "moved", "--yes")
        self.assertEqual((self.root / "moved").read_text(), "real bytes")
        ok("delete", "moved", "--yes")
        self.assertFalse((self.root / "moved").exists())
        self.assertTrue((self.root / "notes 你好.txt").exists())

    def test_collisions_never_overwrite(self):
        for n in ("a", "b"):
            (self.root / n).write_text(n)
        for op in ("copy", "move", "rename"):
            with self.subTest(op=op), self.assertRaises(FileExistsError):
                self.run_action(op, "a", "b")
        for op in ("touch", "mkdir"):
            with self.assertRaises(FileExistsError):
                self.run_action(op, "b")
        self.assertEqual((self.root / "b").read_text(), "b")

    def test_collision_after_plan(self):
        (self.root / "a").touch()
        a = self.ws.plan("rename", "a", "b")
        (self.root / "b").write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.ws.execute(a)
        self.assertEqual((self.root / "b").read_bytes(), b"keep")
        self.assertTrue((self.root / "a").exists())

    def test_atomic_rename_collision_after_recheck(self):
        from treefy_fs import rename_exclusive

        (self.root / "a").touch()

        def race(src, sf, dst, df):
            (self.root / "b").write_text("late arrival")
            rename_exclusive(src, sf, dst, df)

        with (
            patch("treefy_fs.rename_exclusive", race),
            self.assertRaises(FileExistsError),
        ):
            self.run_action("move", "a", "b")
        self.assertEqual((self.root / "b").read_text(), "late arrival")

    def test_paths_and_recursive_policy(self):
        (self.root / "dir").mkdir()
        (self.root / "dir" / "keep").touch()
        for args in [
            ("delete", "."),
            ("touch", "../outside"),
            ("touch", self.base / "off"),
            ("rename", "dir", "../off"),
            ("copy", "dir", "dir/sub"),
            ("move", "dir", "dir/sub"),
            ("delete", "dir"),
        ]:
            with self.subTest(args=args), self.assertRaises(OSError):
                self.run_action(*args)
        self.run_action("delete", "dir", recursive=True)
        self.assertFalse((self.root / "dir").exists())

    @unittest.skipUnless(os.name == "posix", "Unix symlink behavior")
    def test_symlinks_and_broken_links(self):
        off = self.base / "outside"
        off.mkdir()
        (off / "keep").write_text("keep")
        os.symlink(off, self.root / "alias")
        os.symlink(".", self.root / "cycle")
        os.symlink("missing", self.root / "broken")
        self.assertEqual(scan(self.ws, ".").files, 0)
        with self.assertRaises(OSError):
            self.run_action("touch", "alias/new")
        self.run_action("copy", "alias", "copied")
        self.assertEqual(os.readlink(self.root / "copied"), str(off))
        with self.assertRaises(FileExistsError):
            self.run_action("copy", "alias", "broken")
        self.run_action("delete", "alias")
        self.assertEqual((off / "keep").read_text(), "keep")
        self.assertIn("missing", self.command("info", "broken")[1])

    @unittest.skipUnless(os.name == "posix", "Unix permissions")
    def test_restricted_directory(self):
        p = self.root / "locked"
        p.mkdir()
        (p / "not empty").write_text("hidden")
        p.chmod(0)
        try:
            try:
                os.listdir(p)
            except PermissionError:
                pass
            else:
                self.skipTest("process capabilities bypass directory read permissions")
            r = scan(self.ws, ".")
            self.assertEqual((r.bytes, r.skipped), (0, 1))
            self.assertEqual(self.command("size")[0], 1)
            with self.assertRaises(OSError):
                self.run_action("delete", "locked", recursive=True)
        finally:
            p.chmod(0o700)

    @unittest.skipUnless(os.name == "posix", "Unix symlink behavior")
    def test_parent_swapped_after_confirmation(self):
        parent = self.root / "parent"
        parent.mkdir()
        (parent / "item").touch()
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "item").write_text("keep")
        a = self.ws.plan("delete", "parent/item")
        parent.rename(self.root / "original")
        parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            self.ws.execute(a)
        self.assertEqual((outside / "item").read_text(), "keep")
        self.assertTrue((self.root / "original/item").exists())

    def test_selected_entry_replaced(self):
        p = self.root / "item"
        p.touch()
        a = self.ws.plan("delete", p)
        p.rename(self.root / "original")
        p.write_text("replacement")
        with self.assertRaises(Unsafe):
            self.ws.execute(a)
        self.assertEqual(p.read_text(), "replacement")

    def test_simulated_mount_boundary(self):
        d = self.root / "outer"
        d.mkdir()
        p = d / "mount"
        p.mkdir()
        (p / "keep").touch()
        self.ws.mounts.add(p)
        self.assertEqual(scan(self.ws, ".").skipped, 1)
        with self.assertRaises(Unsafe):
            self.run_action("delete", "outer", recursive=True)
        self.assertTrue((p / "keep").exists())

    def test_storage_io_failure_and_missing(self):
        self.assertEqual(self.command("info", "missing")[0], 1)
        self.assertEqual(self.command("size", "missing")[0], 1)
        with patch.object(self.ws, "children", side_effect=OSError("disk not ready")):
            r = scan(self.ws, ".")
            self.assertEqual(r.skipped, 1)
            self.assertIn("disk not ready", r.examples[0])
        total, used, available = disk(self.ws, ".")
        self.assertGreater(total, 0)
        self.assertLessEqual(used + available, total)

    def test_recursive_copy_interruption_rolls_back(self):
        src = self.root / "src"
        src.mkdir()
        (src / "file").write_text("untouched")

        def interrupt(_, out):
            out.write(b"partial")
            raise KeyboardInterrupt

        with (
            patch("treefy_fs.copy_bytes", interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_action("copy", "src", "dst")
        self.assertFalse((self.root / "dst").exists())
        self.assertEqual((src / "file").read_text(), "untouched")
        self.run_action("copy", "src", "dst")
        self.assertEqual((self.root / "dst/file").read_text(), "untouched")

    def test_partial_delete_reported(self):
        p = self.root / "src"
        p.mkdir()
        (p / "a").touch()
        (p / "b").touch()
        original = self.ws.remove_one

        def interrupt(path, entry):
            if path.name == "b":
                raise KeyboardInterrupt
            original(path, entry)

        with (
            patch.object(self.ws, "remove_one", interrupt),
            self.assertRaisesRegex(Unsafe, "1 entries removed"),
        ):
            self.run_action("delete", "src", recursive=True)
        self.assertFalse((p / "a").exists())
        self.assertTrue((p / "b").exists())

    def test_noninteractive_confirmation(self):
        (self.root / "keep").touch()
        with patch("sys.stdin", io.StringIO("yes\n")):
            self.assertEqual(self.command("delete", "keep")[0], 1)
        self.assertTrue((self.root / "keep").exists())

    def test_names_and_search(self):
        self.assertEqual(self.command("touch", "--", "-odd name")[0], 0)
        self.assertEqual(self.command("search", "ODD")[1], "-odd name\n")
        if os.name == "posix":
            (self.root / "x\n\x1b[31m").touch()
            text = self.command("ls")[1]
            self.assertIn(display("x\n\x1b[31m"), text)
            self.assertNotIn("\x1b", text)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO")
    def test_special_preflight(self):
        d = self.root / "src"
        d.mkdir()
        (d / "a").touch()
        os.mkfifo(d / "z")
        with self.assertRaises(Unsafe):
            self.run_action("delete", "src", recursive=True)
        self.assertTrue((d / "a").exists())
        with self.assertRaises(Unsafe):
            self.run_action("copy", "src", "dst")
        self.assertFalse((self.root / "dst").exists())

    @unittest.skipUnless(os.name == "posix", "Unix terminal")
    def test_filter_navigation(self):
        from treefy_ui import Tree

        d = self.root / "folder"
        d.mkdir()
        (d / "leaf").touch()
        tree = Tree(self.ws, self.root)
        tree.toggle(d)
        self.assertIn((d / "leaf", 1), tree.rows)
        tree.query = "LEAF"
        tree.rebuild()
        self.assertEqual(tree.item, d / "leaf")
        tree.go(d)
        self.assertEqual(tree.item, d / "leaf")

    @unittest.skipUnless(os.name == "posix", "POSIX pseudo-terminal")
    def test_personal_storage_defaults(self):
        from treefy_cli import personal_storage

        with patch('treefy_cli.Path.home', return_value=self.root):
            with patch('treefy_cli.in_termux', return_value=False):
                self.assertEqual(personal_storage()[0], self.root)
            with patch('treefy_cli.in_termux', return_value=True):
                root, note = personal_storage()
                self.assertEqual(root, self.root)
                self.assertIn('termux-setup-storage', note)
                alias = self.root / 'storage' / 'shared'
                alias.parent.mkdir()
                phone = self.base / 'phone'; phone.mkdir()
                alias.symlink_to(phone, target_is_directory=True)
                self.assertEqual(personal_storage()[0].resolve(), phone)

    @unittest.skipUnless(os.name == "posix", "POSIX pseudo-terminal")
    def test_real_terminal_session(self):
        import fcntl
        import pty
        import select
        import struct
        import termios
        import time

        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def resize(h, w):
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0))

        resize(24, 90)
        downloads = self.root / 'Downloads'
        downloads.mkdir()
        (downloads / 'personal photo.jpg').touch()
        proc = subprocess.Popen(
            [
                sys.executable,
                "-B",
                str(Path(__file__).with_name("main.py")),

            ],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env={**os.environ, "TERM": "xterm-256color", "HOME": str(self.root), "TERMUX_VERSION": ""},
        )
        buffer = bytearray()

        def wait_for(text):
            end = time.monotonic() + 5
            while text not in buffer and time.monotonic() < end:
                if select.select([master], [], [], 0.1)[0]:
                    buffer.extend(os.read(master, 65536))
            self.assertIn(text, buffer)
            buffer.clear()

        try:
            wait_for(b"FILE EXPLORER")
            os.write(master, b"t")
            wait_for(b"New file path")
            os.write(master, b"terminal note\n")
            wait_for(b"Completed: touch")
            self.assertTrue((self.root / "terminal note").is_file())
            os.write(master, b'L')
            wait_for(b'STORAGE LOCATIONS')
            os.write(master, b'\x1bOB\n')
            wait_for(b'personal photo.jpg')
            os.write(master, b't'); wait_for(b'New file path')
            os.write(master, b'new download\n'); wait_for(b'Completed: touch')
            self.assertTrue((downloads / 'new download').is_file())
            resize(14, 38)
            proc.send_signal(signal.SIGWINCH)
            os.write(master, b"?")
            wait_for(b"KEYBOARD REFERENCE")
            os.write(master, b"\nq")
            self.assertEqual(proc.wait(timeout=5), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
