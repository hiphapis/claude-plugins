#!/usr/bin/env python3
"""List temp files a worktree's work left OUTSIDE the worktree. Read-only.

    python3 temp_leftovers.py <worktree> [--root DIR]... [--ignore GLOB]...

One tab-separated row per candidate: CLASS  SIZE  PATH  EVIDENCE
  OWNED    this worktree's sessions used it; no other live directory's session names it
  SHARED   a session of another live worktree or project names it too
  BUSY     a running process has it open
  NAME     weak evidence only: a name match, an ambiguous mention, or an earlier audit
  HARNESS  scratch space the agent harness created for these sessions
Lines starting with '#' say what was scanned and what was left out. '# UNVERIFIED'
means part of the check did not run.

Real directory entries are matched against the session logs, never the reverse, and
every ambiguity lowers the class: a wrong OWNED ends in someone deleting live files.
Exit 2 means the scan failed. Python 3.9+, standard library only.
"""

from __future__ import annotations

import argparse
import fnmatch
import mmap
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

# Shared by many projects, or owned by the OS and long-running tools.
IGNORE = [
    "claude-host-*", "claude-mcp-*", "codex-app-tools-*", "codex-browser-use", "cc-socks",
    "node-compile-cache", "pytest-of-*", "tmux-*", "ssh-*", "systemd-*", "com.*", "powerlog",
    ".X*", ".ICE-unix", ".font-unix", ".com.*", ".orca-*", ".dotnet", ".s.PGSQL.*",
]
SELF = "temp_leftovers.py"
CWD = re.compile(r'"cwd":\s*"((?:[^"\\]|\\.)*)"')
TIME = re.compile(r'"timestamp":\s*"([^"]+)"')
COLOR = re.compile(r"\\u001b\[[\d;]*m$", re.I)
NAME = r"[^\s\"'\\/`$()<>|;,:*?{}\[\]]+"
WORD = re.compile(r"[A-Za-z0-9_.+@-]")


def git(wt: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(wt), *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"git {args[0]} failed")
    return r.stdout


def spellings(path: Path) -> list[str]:
    """macOS temp paths appear with and without /private."""
    real = str(path.resolve())
    out = {str(path), real}
    if real.startswith("/private/"):
        out.add(real[len("/private"):])
    return sorted(out)


def slug(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def read_text(path: str) -> str:
    if path.endswith(".zst"):
        r = subprocess.run(["zstd", "-dcq", path], capture_output=True)
        if r.returncode:
            raise OSError(f"cannot decompress {path}")
        return r.stdout.decode("utf-8", "replace")
    with open(path, encoding="utf-8", errors="replace", newline="\n") as f:
        return f.read()


def resolve(token: str, after: str, names: frozenset) -> list[tuple[str, bool]]:
    """Directory entries a path token may mean, each with 'is this certain?'."""
    if not token.strip("."):
        return []
    if after and after in "*?{[$":
        return [(n, False) for n in names if n.startswith(token)]
    spaced = [(n, False) for n in names if n.startswith(token + " ")] if after in (" ", "\\") else []
    for t in (token, token.rstrip(".")):
        if t in names:
            return [(t, not spaced), *spaced]
    # "/tmp/ev에 저장": text glued to the end of a path.
    glued = [n for n in names if token.startswith(n) and not WORD.match(token[len(n)])]
    return ([(max(glued, key=len), False)] if glued else []) + spaced


def cwds_at(text: str, pos: int, cache: dict) -> tuple[str, ...]:
    """Every cwd recorded on the line at pos, else the nearest one before it, else after it."""
    start = text.rfind("\n", 0, pos) + 1
    if start not in cache:
        end = text.find("\n", pos)
        found = CWD.findall(text, start, end if end != -1 else len(text))
        if not found:
            i = text.rfind('"cwd":', 0, start)
            m = CWD.match(text, i) if i != -1 else CWD.search(text, pos)
            found = [m.group(1)] if m else [""]
        cache[start] = tuple(dict.fromkeys(found))
    return cache[start]


def scan(job: tuple) -> tuple[str, dict, set, str, str, str]:
    """(file, {(root, name, cwd, certain): count}, cwds seen, first time, audit time, error)."""
    path, prefixes, names = job
    try:
        text = read_text(path)
    except OSError as e:
        return path, {}, set(), "", "", str(e)
    hits: Counter = Counter()
    audit = text.find(SELF)
    cache: dict = {}
    lines: dict = {}
    for pattern, root in prefixes:
        for m in re.finditer(rf"{pattern}/+((?:claude-\d+/(?:s/)?)?{NAME})(.?)", text):
            start = m.start()
            lead = text[max(0, start - 24):start]
            before = lead[-1:]
            clear = not before or lead.endswith(("\\n", "\\t", "\\r", "file://")) or COLOR.search(lead)
            if not clear and (before.isalnum() or before in "_.-~}/"):
                continue
            token = m.group(1)
            # "host:/tmp/x" is remote and "$(...)/tmp/x" is somewhere else.
            sure = bool(clear) or before not in ":)"
            key = (root, token, m.group(2))
            if key not in cache:
                longer = [n for n in names[root] if len(n) > len(token) and n.startswith(token)]
                cache[key] = resolve(token, m.group(2), names[root]), longer
            found, longer = cache[key]
            full = [n for n in longer if text.startswith(n, m.start(1))]
            cwds = cwds_at(text, start, lines)
            # From the first audit on, a mention may just be the audit's own report.
            sure = sure and not full and len(cwds) == 1 and not 0 <= audit < start
            for name, certain in dict([*found, *((n, False) for n in full)]).items():
                for cwd in cwds:
                    hits[root, name, cwd, certain and sure] += 1
    first = TIME.search(text)
    at = TIME.search(text, text.rfind("\n", 0, audit) + 1) if audit >= 0 else None
    return (path, dict(hits), {c for c in cwds_at(text, 0, lines) if c},
            first.group(1) if first else "", at.group(1) if at else "", "")


def spelled(name: str) -> set[bytes]:
    """Byte forms of a name: Unicode composition differs on macOS, and case may."""
    forms = {f(name) for f in (str, str.lower, str.upper, str.capitalize)}
    return {unicodedata.normalize(n, f).encode() for f in forms for n in ("NFC", "NFD")}


def find_names(job: tuple) -> tuple[set, set, str]:
    """(names that occur anywhere in the log, every cwd it records, error)."""
    path, needles = job
    try:
        if path.endswith(".zst"):
            data = read_text(path).encode()
            return search(data, needles)
        with open(path, "rb") as f:
            if not os.fstat(f.fileno()).st_size:
                return set(), set(), ""
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return search(data, needles)
    except OSError as e:
        return set(), set(), str(e)


def search(data, needles: dict) -> tuple[set, set, str]:
    hit = {n for n, forms in needles.items() if any(data.find(b) != -1 for b in forms)}
    found = set(re.findall(rb'"cwd":\s*"((?:[^"\\]|\\.)*)"', data)) if hit else set()
    return hit, {c.decode("utf-8", "replace") for c in found}, ""


def run_all(fn, jobs: list) -> list:
    if len(jobs) <= 20:
        return list(map(fn, jobs))
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        return list(pool.map(fn, jobs, chunksize=4))


def session_files(notes: list[str]) -> list[str]:
    home = Path.home()
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    files = []
    for base in (claude, codex / "sessions", codex / "archived_sessions"):
        for d, _, fs in os.walk(base, onerror=lambda e: None if isinstance(e, FileNotFoundError)
                                else notes.append(f"UNVERIFIED: {e}")):
            files += [os.path.join(d, f) for f in fs if f.endswith((".jsonl", ".jsonl.zst"))]
    if any(f.endswith(".zst") for f in files) and not shutil.which("zstd"):
        notes.append("UNVERIFIED: compressed Codex sessions were not scanned (zstd not installed)")
        files = [f for f in files if not f.endswith(".zst")]
    return sorted(files, key=os.path.getsize, reverse=True)


def temp_roots(extra: list[str], only: bool, notes: list[str]) -> list[Path]:
    roots = [] if only else [Path("/tmp"), Path(tempfile.gettempdir())]
    for r in extra:
        p = Path(os.path.expanduser(r))
        if p.is_dir():
            roots.append(p)
        else:
            notes.append(f"UNVERIFIED: root not found: {r}")
    kept = []
    for p in dict.fromkeys(r.resolve() for r in roots):
        if re.fullmatch(r"claude-\d+", p.name):
            notes.append(f"harness directory is only checked from its parent, not as a root: {p}")
        else:
            kept.append(p)
    return kept


def used_since(path: Path, since: float) -> bool:
    """Anything in it changed after since? A directory's own mtime misses rewritten files,
    and mtime alone misses files copied with their old date."""
    def recent(p: str) -> bool:
        st = os.lstat(p)
        return max(st.st_mtime, st.st_ctime) >= since

    if recent(str(path)):
        return True
    for d, dirs, files in os.walk(path):
        for n in dirs + files:
            try:
                if recent(os.path.join(d, n)):
                    return True
            except OSError:
                pass
    return False


def open_paths(notes: list[str]) -> list[tuple[str, str]]:
    """(pid, path) of every file and working directory this user's processes have open."""
    try:
        r = subprocess.run(["lsof", "-nPw", "-u", str(os.getuid()), "-Fpn"], capture_output=True, timeout=40)
        # Outside a UTF-8 locale lsof prints non-ASCII bytes as \\xNN.
        raw = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]), r.stdout)
        out = raw.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    if not out:
        notes.append("UNVERIFIED: could not check for running processes (lsof)")
    pid, found = "", []
    for line in out.splitlines():
        if line[:1] == "p":
            pid = line[1:]
        elif line[:2] == "n/":
            found.append((pid, line[1:]))
    return found


def size(path: Path) -> str:
    r = subprocess.run(["du", "-sh", str(path)], capture_output=True, text=True)
    return r.stdout.split("\t")[0].strip() or "?"


def main() -> int:
    ap = argparse.ArgumentParser(description="List temp files a worktree left outside itself (read-only).")
    ap.add_argument("worktree", type=Path)
    ap.add_argument("--root", action="append", default=[], help="extra temp directory to look in")
    ap.add_argument("--ignore", action="append", default=[], help="name pattern to leave out")
    ap.add_argument("--only-roots", action="store_true", help="look only in --root directories")
    a = ap.parse_args()

    wt = Path(git(a.worktree, "rev-parse", "--show-toplevel").rstrip("\n")).resolve()
    trees = [Path(l[9:]).resolve() for l in git(wt, "worktree", "list", "--porcelain").splitlines()
             if l.startswith("worktree ")]
    branch = git(wt, "branch", "--show-current").strip()
    created = (wt / ".git").stat().st_mtime
    notes: list[str] = []
    roots = temp_roots(a.root, a.only_roots, notes)

    # 1. Real entries that could be leftovers.
    names: dict[Path, set] = {r: set() for r in roots}
    ignored: set[Path] = set()
    slugs = {slug(s) for s in spellings(wt)}
    for root in roots:
        for e in root.iterdir():
            st = e.lstat()
            if stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
                continue
            if re.fullmatch(r"claude-\d+", e.name):
                scratch = [*e.glob("s/*"), *(e / s for s in slugs if (e / s).is_dir())]
                names[root] |= {str(p.relative_to(root)) for p in scratch}
            else:
                names[root].add(e.name)
                if any(fnmatch.fnmatch(e.name, g) for g in IGNORE + a.ignore):
                    ignored.add(e)
        for n in list(names[root]):
            real = (root / n).resolve()
            if any(real == r or real in r.parents for r in roots):
                names[root].discard(n)
            elif any(real == t or real in t.parents for t in trees):
                names[root].discard(n)
                notes.append(f"left out, contains a worktree: {root / n}")

    # 2. Which sessions name them.
    prefixes = [(re.escape(s), r) for r in roots for s in spellings(r)]
    tmpdir = Path(tempfile.gettempdir()).resolve()
    if tmpdir in roots:
        prefixes.append((r'\$(?:TMPDIR\b|\{TMPDIR[^}\n]*\})(?:\\?")?', tmpdir))
    frozen = {r: frozenset(n) for r, n in names.items()}
    logs = session_files(notes)
    # Only logs written since the worktree appeared can hold its own work.
    files = [f for f in logs if os.stat(f).st_mtime >= created]
    results = run_all(scan, [(f, prefixes, frozen) for f in files])
    audits = {f[:-len(".jsonl")]: at for f, _, _, _, at, _ in results if at}

    places: dict[str, str] = {}

    def place(cwd: str) -> str:
        """'' = this worktree, 'gone' = directory deleted, else a label for the report."""
        if cwd not in places:
            p = Path(cwd).resolve() if cwd else None
            tree = max((t for t in trees if p and (p == t or t in p.parents)),
                       key=lambda t: len(t.parts), default=None)
            if tree == wt:
                places[cwd] = ""
            elif tree:
                places[cwd] = f"{'main' if tree == trees[0] else 'linked'}:{tree}"
            elif p is None:
                places[cwd] = "other:unknown"
            else:
                places[cwd] = f"other:{p}" if p.is_dir() else "gone"
        return places[cwd]

    sure, vague, others = Counter(), Counter(), defaultdict(Counter)
    count, seen = Counter(), set()
    for f, hits, cwds, began, _, error in results:
        # A subagent started after its session's audit was looking, not working.
        after_audit = any(f.startswith(k + os.sep) and began >= at for k, at in audits.items())
        if error:
            notes.append(f"UNVERIFIED: {error}")
        where = {place(c) for c in cwds} | {place(c) for _, _, c, _ in hits}
        seen |= where
        if "" in where:
            count["codex" if "rollout-" in f or "/.codex/" in f else "claude"] += 1
        for (root, name, cwd, certain), n in hits.items():
            label, path = place(cwd), root / name
            if label == "":
                (sure if certain and not after_audit else vague)[path] += n
            elif label != "gone":
                others[path][label] += n

    # 3. Names that match without any session.
    issue = re.search(r"(?:^|[/_-])(?:issue[-_]?)?#?(\d+)(?=$|[-_])", branch)
    keys = [re.escape(k) for k in {wt.name, branch.rsplit("/", 1)[-1]}
            if len(k) >= 5 and k not in ("master", "develop")]
    if issue:
        keys.append(rf"issue[-_]?{issue.group(1)}")
    named = re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(keys)})(?![A-Za-z0-9])", re.I) if keys else None

    # 4. Classify.
    rows, older = [], []
    for root in roots:
        for name in sorted(names[root]):
            path = root / name
            own_scratch = "/" in name and path.name in slugs
            harness = "/" in name
            by_name = not harness and named and named.search(name)
            if not (sure[path] or vague[path] or own_scratch or by_name) or not os.path.lexists(path):
                continue
            if own_scratch:
                for t in trees:
                    if t != wt and slugs & {slug(s) for s in spellings(t)}:
                        others[path][f"{'main' if t == trees[0] else 'linked'}:{t}"] += 1
            if path in ignored:
                if sure[path]:
                    notes.append(f"left out by an ignore pattern, though used here: {path}")
            elif not harness and not used_since(path, created):
                older.append(str(path))
            elif others[path]:
                also = ", ".join(f"{k}({n})" for k, n in others[path].most_common())
                rows.append(["SHARED", path, f"{sure[path] + vague[path]} refs here; also {also}"])
            elif own_scratch or (harness and sure[path]):
                rows.append(["HARNESS", path, f"{sure[path]} refs"])
            elif sure[path]:
                rows.append(["OWNED", path, f"{sure[path]} refs"])
            else:
                rows.append(["NAME", path, f"{vague[path]} unclear refs" if vague[path] else "name match only"])

    # Last check before OWNED: does any other live directory's log, of any age, hold the
    # bare name? This catches spellings the path matching cannot ("cd /tmp && ls ev").
    owned = {r[1].name: spelled(r[1].name) for r in rows if r[0] == "OWNED"}
    if owned:
        users = defaultdict(set)
        for hit, cwds, error in run_all(find_names, [(f, owned) for f in logs]):
            if error:
                notes.append(f"UNVERIFIED: {error}")
            for n in hit:
                users[n] |= {place(c) for c in cwds or ("",)} - {"", "gone"}
        for r in rows:
            if r[0] == "OWNED" and users[r[1].name]:
                r[0], r[2] = "NAME", f"{r[2]}; name also appears in {', '.join(sorted(users[r[1].name]))}"

    if any(r[0] != "SHARED" for r in rows):
        opened = open_paths(notes)
        for r in rows:
            starts = tuple(s + "/" for s in spellings(r[1]))
            pids = sorted({pid for pid, p in opened if (p + "/").startswith(starts)}, key=int)
            if pids and r[0] != "SHARED":
                r[0], r[2] = "BUSY", f"{r[2]}; open in pid {', '.join(pids)}"

    for cls, path, why in rows:
        print(f"{cls}\t{size(path)}\t{path}\t{why}")
    print(f"# sessions: claude={count['claude']} codex={count['codex']} (scanned {len(files)} logs)")
    print(f"# roots: {' '.join(map(str, roots))}")
    for t in trees[1:]:
        if t != wt and t.is_dir() and f"linked:{t}" not in seen:
            print(f"# no session logs for live worktree, its use is unknown: {t}")
    for p in older:
        print(f"# left out, older than the worktree: {p}")
    for n in notes:
        print(f"# {n}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError) as e:
        print(f"temp_leftovers: {e}", file=sys.stderr)
        sys.exit(2)
