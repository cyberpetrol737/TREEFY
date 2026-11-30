# Treefy

A keyboard-driven filesystem tree and a scriptable command-line toolkit. Both interfaces work on the real filesystem and enforce the same workspace boundary. No database, background service, telemetry, or network access at runtime. MIT licensed.

## Start from a clone

Python **3.10 or newer** is required. Replace `<repository-url>` with the URL of the repository hosting your copy, or extract the source archive and open its directory.

```sh
git clone <repository-url> Treefy
cd Treefy
python main.py
```

Use `python3` if that is your Python 3 command. Even from inside the clone, this opens **your storage**, not the source-code directory: Android shared storage in Termux when accessible, otherwise your home folder. Use Right to expand folders and **L** to switch to another storage location. To lock the explorer to one folder, use `python main.py --root "$HOME/Downloads"`. You can use **all** direct commands before installation: `python main.py tree -d 2`. Running a clone does **not** register a global command.

### Install the `treefy` command

From the cloned directory, `pipx install .` installs an isolated command if you already use pipx. Run `pipx ensurepath` and reopen the terminal if the launcher directory is not on PATH. Alternatively, install in a virtual environment outside the checkout:

```sh
python -m venv "$HOME/.treefy-env"
. "$HOME/.treefy-env/bin/activate"
python -m pip install .
treefy help
```

The second method exposes `treefy` **while the environment is active**. Building uses setuptools; pip may download build tools. No third-party runtime packages are required on Unix with curses. Uninstall with `pipx uninstall treefy-terminal` or, in the environment, `python -m pip uninstall treefy-terminal`.

### Android / Termux

```sh
pkg install python git
termux-setup-storage
```

Approve Android's storage permission, then launch `python main.py`. Expand `Download`, `DCIM`, or another folder in the tree. If Treefy was already open in Termux home, press **L** and choose **Android shared storage**. Use an existing accessible folder. The explicitly selected root is resolved once, so the Termux storage alias works without following links found during traversal. No root privileges are needed. Android scoped storage still applies; Treefy cannot grant access to restricted folders. Emulated storage may lack symbolic links, Unix permission bits, or exclusive rename support. Use the Termux home directory to keep Unix semantics. Never run Treefy through `sudo` to bypass a refusal.

### Other platforms

| Platform | Notes |
|---|---|
| Linux | Standard Python with curses. Mutations use directory-relative handles and no-follow traversal; rename/move require Linux `renameat2` support. |
| macOS | Python 3.10+ with curses; exclusive rename uses `renameatx_np`. |
| Windows | Direct commands do not import curses. In PowerShell use `py -m venv "$HOME\treefy-env"`, then `& "$HOME\treefy-env\Scripts\python.exe" -m pip install '.[tui]'`. Launch `& "$HOME\treefy-env\Scripts\treefy.exe"`. The extra installs `windows-curses` if available for your interpreter. Reparse directories are not traversed; link copies are refused. |

The automated test suite includes POSIX-specific tests. Linux results do not certify native Android, macOS or Windows behavior. Windows path checks are not descriptor-anchored: use only a workspace whose contents and ancestors other processes cannot maliciously replace. On all platforms Treefy is a personal file manager, not a sandbox for hostile concurrent writers.

## Workspace and command reference

`treefy [--root DIR] [COMMAND]`. Put `--root` **before** the command. The bare explorer defaults to personal storage. Direct commands (including `cd DIR`) still use the launching shell's current directory by default, so existing scripts do not unexpectedly act on personal files. Paths are interpreted literally relative to the root in direct mode (relative to the displayed directory in the explorer). Absolute paths must remain inside the root. `..` components are rejected; use the explorer's parent action instead. Quote spaces, wildcard characters and other shell metacharacters. Use `--` before positional names that start with a dash.

| Command | Behavior |
|---|---|
| `treefy` | Launch the interactive explorer. Requires a real terminal. |
| `tree [PATH] [-d DEPTH]` | Print the tree; default depth 3, depth 0 shows only the starting item. |
| `ls [DIR]` | List immediate children, including dotfiles, and regular-file sizes. `/` marks directories; `@` marks links. |
| `pwd` | Print the resolved workspace root. |
| `cd DIR` | Open the explorer at a directory inside the workspace. Cannot change the parent shell's directory and does not save a hidden working directory. |
| `search TEXT [PATH]` | Recursive case-insensitive literal name search. Prints paths relative to the root. |
| `info PATH` | Show type, mode, modification time, file or link entry size, and literal link target when applicable. |
| `size [PATH]` | Sum logical regular-file bytes recursively. |
| `storage [PATH]` | Show total, used, available volume space, and logical usage under PATH. |
| `large [PATH] [--limit N]` | Rank the largest regular files; default 10, largest first. |
| `mkdir DIR` | Create one new directory. Parent must already exist. |
| `touch FILE` | Exclusively create an empty file. Unlike Unix touch, existing files are not updated. |
| `copy SRC DEST` | Copy a file, link (POSIX), or whole directory; never overwrite or merge. |
| `move SRC DEST [--yes]` | Confirm and move using a no-replace rename. |
| `rename PATH NEW_NAME [--yes]` | Confirm and rename in the same directory. NEW_NAME must be one filename. |
| `delete PATH [-r] [--yes]` | Confirm permanent deletion. A nonempty directory additionally requires `-r`. |
| `help [COMMAND]`, `COMMAND -h` | Show global or per-command help. |

For copy and move, if DEST is an existing directory, the actual target is `DEST/source-name`. That child must not exist. A trailing slash does not create a destination directory. Move/rename/delete require typing the literal `yes` in a terminal unless `--yes` is supplied. Piped input is not authorization. `--yes` never overrides path, collision, or boundary checks.

```sh
treefy --root "$HOME/Downloads" tree -d 2
treefy mkdir Projects
treefy touch 'project notes.txt'
treefy copy 'project notes.txt' Projects/
treefy search 'project'
treefy info 'Projects/project notes.txt'
treefy rename 'Projects/project notes.txt' 'meeting notes.txt'
treefy move 'Projects/meeting notes.txt' .
treefy size Projects
treefy large . --limit 5
treefy delete 'meeting notes.txt'
treefy touch -- '-draft'
```

Normal output is on stdout; prompts and errors go to stderr. Exit status: **0** completed, **1** refused/failed/cancelled/partial, **2** invalid command syntax, **130** keyboard interruption unless a partial-operation diagnostic takes precedence. Names are displayed with unsafe control and formatting characters escaped; output is intended for humans, not as a lossless pathname serialization.

## Explorer keys

| Key | Action |
|---|---|
| Up / Down, Page Up / Page Down | Select one entry or move one screen. |
| Right / Left | Expand or descend into an expanded branch / collapse or select its parent. |
| Enter | Enter the selected directory, or inspect a file/link without executing it. |
| Backspace | Go to the parent directory, stopping at the workspace root. |
| `/`, Esc | Filter loaded names; Esc clears the filter. Filtering never changes filesystem contents. |
| `s` | Search descendants by name. Select a result and press Enter to jump to it. Interactive search stops at 500 matches; direct search is uncapped. |
| `i`, `u` | Inspect selection / scan current directory, show capacity, usage and top ten files. |
| `n`, `t` | Create a directory / file in the **current directory**. |
| `c`, `m`, `r`, `d` | Copy / move / rename / delete the **selected entry**. Mutating review shows full paths; type `yes` for move, rename or deletion. |
| `L` | Select home, shared storage (Termux), a common folder, or another absolute folder path. Disabled for `--root` and `cd` sessions so their boundary stays fixed. |
| `g` | Reload current directory and collapse the tree. |
| `?`, `q` | Open keyboard reference / quit. |
| Esc, Enter | Cancel a prompt / submit text. In a details panel, either key returns. |
| Ctrl-C | Interrupt an operation or scan; at the main input prompt, quit and restore the terminal. |

Only expanded branches are loaded. The viewport follows selection; wide terminals show a details column and narrow terminals use a status line. Directory sizes are not calculated on navigation. Press `g` after external changes. Android keyboards can use Termux's extra-keys row for arrows and Ctrl.

## Safety and accounting

- Choose the smallest useful workspace. Treefy rejects root mutations, writes in known system locations, links as intermediate directories, recursive self-copies and filesystem-root workspaces for writing. It never elevates privileges. A protected-path list cannot identify every vendor-specific system file: do not choose system or shared, untrusted directories for writable work.
- Symlinks (including broken ones) are inspected without resolving their targets. POSIX copy recreates the link's **literal target**; a relative link may therefore mean something different after copying. Delete removes the link itself. FIFOs, sockets, devices and unsupported reparse points are not copied or deleted.
- Traversal stays on the root device. Linux additionally checks mount points visible in `/proc/self/mountinfo` when the workspace opens. Do not change mounts during an operation. Where mount information is unavailable, same-device aliases may be indistinguishable; avoid workspaces with untrusted mounts. Open a different filesystem by deliberately choosing it as the root.
- Creates and copy destinations use exclusive creation. Move/rename use no-replace OS primitives or fail; cross-device moves are not converted into copy-and-delete. To transfer between separate workspace roots, use a separate explicitly authorized OS tool. Copy creates private files/directories where supported; it copies content, **not** permissions, timestamps, sparse layout, extended attributes, ACLs or hard-link relationships. It is not a backup tool.
- Copy errors/interrupts trigger best-effort removal of only recorded new entries, checking identity before removal. Incomplete copies can be visible while working; inspection is required after process termination or power loss. Recursive delete checks the tree before removal, but is **not atomic and has no undo**. If interrupted partway, Treefy reports the completed removal count. Keep backups.
- Logical totals count each regular-file **name** once (hard links count separately), exclude directory metadata, symlink targets and special files, and do not equal allocated disk blocks. Volume availability can exclude reserved blocks. Scans are live estimates, not snapshots. Permission and I/O failures produce partial results, a skip count and example diagnostics, not a claim of a complete zero-byte directory.
- Traversal is iterative. Largest-file ranking retains only the requested number of candidates; directory sorting still needs memory proportional to directory width and pending traversal entries. Recursive copy retains a cleanup record per created entry.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `treefy` not found | Use `python main.py`, activate the install environment, or check pipx's PATH setup. |
| Explorer requires a terminal / curses error | Run directly in a terminal rather than a pipe or IDE output panel. Check `TERM`, terminal size and curses support. Direct commands work without curses. |
| Permission denied on Android | Confirm Android granted Termux storage access; use an existing accessible root. Some Android directories remain restricted by design. |
| Destination already exists | Choose a new name. There is deliberately no overwrite flag. |
| Boundary or symlink refusal | Open the intended real directory as a new `--root`; do not use an intermediate link or `..`. |
| Atomic rename unsupported | For entries within one workspace, copy to a fresh name, verify the contents, then separately authorize deletion. Do not delete after a partial copy. |
| Scan incomplete | Read skipped-path errors, correct access if appropriate and rerun. Files may change between entries. |

## Development

All source, tests, packaging metadata and documentation are in the repository root. `main.py` launches `treefy_cli.py`. `treefy_ui.py` provides curses navigation; both clients use `treefy_fs.py` for workspace validation and mutations and `treefy_storage.py` for scans. The build declares all installable modules explicitly. Python/build tools may generate ignored cache and build directories locally; none belongs in the repository.

```sh
python -B -m unittest -v test_treefy
```

Tests use temporary workspaces, deliberate I/O and interruption faults, real permission changes when running unprivileged, no-replace races, and a POSIX pseudo-terminal session. No real user files are used as mutation targets. See `LICENSE` for the MIT license.
