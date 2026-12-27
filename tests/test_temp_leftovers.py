"""worktree-teardown/scripts/temp_leftovers.py: 워크트리 밖 임시파일 후보 찾기.

후보를 잘못 고르면 남의 작업 파일을 지우라고 제안하게 된다. 그래서 "찾는다"보다
"공유·무관한 것을 소유로 내지 않는다"를 더 많이 검사한다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pytest

from conftest import PLUGINS_DIR

SCRIPT = PLUGINS_DIR / "worktree-teardown" / "skills" / "worktree-teardown" / "scripts" / "temp_leftovers.py"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(cwd), *args],
        check=True, capture_output=True,
    )


class Env:
    def __init__(self, base: Path):
        self.base = base.resolve()
        self.tmp = self.base / "tmp"
        self.home = self.base / "home"
        self.main = self.base / "repo"
        for d in (self.tmp, self.home, self.main):
            d.mkdir()
        git(self.main, "init", "-q", "-b", "main")
        git(self.main, "commit", "-q", "--allow-empty", "-m", "init")
        self.target = self.add("issue-66")
        self.other = self.add("loan-dock")

    def add(self, name: str, parent: Path | None = None) -> Path:
        path = (parent or self.base / "wt") / name
        git(self.main, "worktree", "add", "-q", "-b", f"me/{name}", str(path))
        return path

    def session(self, wt: Path, text: str, sid: str = "s1", cwd: Path | None = None) -> None:
        d = self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(wt))
        d.mkdir(parents=True, exist_ok=True)
        rec = {"cwd": str(cwd or wt), "text": text}
        with (d / f"{sid}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")

    def temp(self, name: str) -> Path:
        p = self.tmp / name
        p.mkdir(parents=True)
        (p / "a.png").write_bytes(b"x" * 100)
        return p

    def run(self, *args: str, wt: Path | None = None, **env: str) -> subprocess.CompletedProcess:
        full = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "CODEX"))}
        full.update(HOME=str(self.home), TMPDIR=str(self.tmp), **env)
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(wt or self.target), "--only-roots", "--root", str(self.tmp), *args],
            env=full, capture_output=True, text=True, timeout=30,
        )

    def rows(self, *args: str, **kw) -> dict[str, str]:
        r = self.run(*args, **kw)
        assert r.returncode == 0, r.stderr
        out = {}
        for line in r.stdout.splitlines():
            cols = line.split("\t")
            if len(cols) == 4:
                out[cols[2]] = cols[0]
        return out


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_path_in_own_transcript_is_owned(env):
    p = env.temp("evidence")
    env.session(env.target, f"cp shot.png {p}/a.png")
    assert env.rows() == {str(p): "OWNED"}


def test_tmpdir_variable_is_resolved(env):
    p = env.temp("gate-logs")
    env.session(env.target, "npm test > ${TMPDIR}/gate-logs/out.log")
    assert env.rows() == {str(p): "OWNED"}


def test_path_used_by_another_live_worktree_is_shared(env):
    p = env.temp("uw-issue66")
    env.session(env.target, f"ls {p}")
    env.session(env.other, f"ls {p}")
    r = env.run()
    assert env.rows() == {str(p): "SHARED"}
    assert "loan-dock" in r.stdout


def test_use_by_the_auditing_session_still_counts(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    env.session(env.main, f"server --data {p}", sid="auditor")
    assert env.rows(CLAUDE_CODE_SESSION_ID="auditor") == {str(p): "SHARED"}


def test_name_match_without_transcript_is_only_a_candidate(env):
    a, b = env.temp("issue66-review"), env.temp("x-issue-66.d")
    env.temp("issue660-review")
    env.temp("unrelated")
    assert env.rows() == {str(a): "NAME", str(b): "NAME"}


def test_unreferenced_entry_is_not_listed(env):
    env.temp("somebody-else")
    env.session(env.target, "no temp here")
    assert env.rows() == {}


def make_worktree_newer(env) -> None:
    """ctime은 되돌릴 수 없으므로 워크트리와 세션 기록 쪽을 미래로 옮긴다."""
    t = time.time() + 1000
    os.utime(env.target / ".git", (t, t))
    for f in env.home.rglob("*.jsonl"):
        os.utime(f, (t + 1, t + 1))


def test_entry_older_than_worktree_is_reported_not_listed(env):
    p = env.temp("old")
    env.session(env.target, f"ls {p}")
    make_worktree_newer(env)
    assert env.rows() == {}
    assert f"older than the worktree: {p}" in env.run().stdout


def test_colliding_project_dir_is_separated_by_cwd(env):
    """한글 경로는 모두 '-'로 바뀌어 다른 프로젝트와 같은 폴더를 쓴다."""
    p = env.temp("theirs")
    env.session(env.target, f"ls {p}", cwd=env.base / "elsewhere")
    assert env.rows() == {}


def test_entry_containing_a_worktree_is_never_listed(env):
    wt = env.add("nested", parent=env.tmp / "issue-66-area")
    env.session(env.target, f"cd {wt}")
    r = env.run()
    assert env.rows() == {}
    assert "contains a worktree" in r.stdout


def test_harness_scratchpad_is_classed_separately(env):
    p = env.temp("claude-501/s/123456")
    env.session(env.target, f"scratchpad: {p}/scratchpad")
    assert env.rows() == {str(p): "HARNESS"}


def test_codex_session_is_scanned(env):
    p = env.temp("evidence")
    d = env.home / ".codex" / "sessions" / "2026"
    d.mkdir(parents=True)
    # Codex는 첫 레코드의 payload에만 cwd를 적는다
    (d / "r.jsonl").write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": str(env.target)}}) + "\n"
        + json.dumps({"cmd": f"ls {p}"}) + "\n"
    )
    assert env.rows() == {str(p): "OWNED"}
    assert "codex=1" in env.run().stdout


def test_ignore_pattern(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    assert env.rows("--ignore", "evid*") == {}


def test_reports_when_no_session_was_found(env):
    r = env.run()
    assert "sessions: claude=0 codex=0" in r.stdout


def test_failure_is_not_silent(env, tmp_path):
    r = env.run(wt=tmp_path / "missing")
    assert r.returncode == 2 and r.stderr


def test_script_never_writes_or_deletes(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    before = sorted(str(x) for x in env.base.rglob("*"))
    env.run()
    assert sorted(str(x) for x in env.base.rglob("*")) == before


# --- 리뷰에서 재현된 오판 사례 ---


@pytest.mark.parametrize("text", ["ls {t}/...", "ls {t}/.", "ls {t}/../x", "rm {t}/*", "cd {t}/"])
def test_temp_root_itself_is_never_listed(env, text):
    env.temp("unrelated")
    env.session(env.target, text.format(t=env.tmp))
    assert env.rows() == {}


def test_path_at_line_start_counts(env):
    p = env.temp("evidence")
    env.session(env.target, f"out:\n{p}/a.png")
    assert env.rows() == {str(p): "OWNED"}
    env.session(env.other, f"out:\n{p}/a.png")
    assert env.rows() == {str(p): "SHARED"}


def test_session_started_in_a_subdirectory_counts(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    env.session(env.other / "packages" / "app", f"ls {p}")
    assert env.rows() == {str(p): "SHARED"}


def test_session_stored_under_main_but_run_in_target_counts(env):
    p = env.temp("evidence")
    env.session(env.main, f"ls {p}", cwd=env.target)
    assert env.rows() == {str(p): "OWNED"}


@pytest.mark.parametrize("name,text", [("my", "cp a '{t}/my folder'"), ("build", "rm {t}/build*.log")])
def test_truncated_name_is_not_owned(env, name, text):
    env.temp(name)
    env.temp("my folder")
    env.session(env.target, text.format(t=env.tmp))
    assert "OWNED" not in env.rows().values()


def test_korean_particle_after_a_path_still_counts_as_use(env):
    p = env.temp("ev")
    env.session(env.target, f"ls {p}")
    env.session(env.other, f"{p}에 저장")
    assert env.rows() == {str(p): "SHARED"}


@pytest.mark.parametrize("prefix", ["~", "${ROOT}", "/data"])
def test_other_directory_with_the_same_tail_is_not_a_match(env, prefix):
    env.temp("ev")
    env.session(env.target, f"ls {prefix}{env.tmp}/ev")
    assert env.rows() == {}


def test_nested_root_does_not_expose_its_parent(env):
    p = env.temp("user/1000/ev")
    env.session(env.target, f"ls {p}")
    assert env.rows("--root", str(env.tmp / "user" / "1000")) == {str(p): "OWNED"}


def test_mention_after_an_audit_is_not_use(env):
    p = env.temp("issue66-x")
    env.session(env.target, "python3 temp_leftovers.py .")
    env.session(env.target, f"NAME {p}")
    assert env.rows() == {str(p): "NAME"}


def test_use_by_another_project_is_shared(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    alien = env.base / "alien"
    alien.mkdir()
    env.session(alien, f"ls {p}")
    assert env.rows() == {str(p): "SHARED"}
    assert f"other:{alien}" in env.run().stdout


def test_use_by_a_deleted_worktree_does_not_block(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    env.session(env.base / "gone", f"ls {p}")
    assert env.rows() == {str(p): "OWNED"}


def test_main_and_linked_worktrees_are_told_apart(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    env.session(env.main, f"ls {p}")
    env.session(env.other, f"ls {p}")
    out = env.run().stdout
    assert f"main:{env.main}" in out and f"linked:{env.other}" in out


def test_missing_root_is_reported(env):
    assert "UNVERIFIED: root not found" in env.run("--root", str(env.base / "typo")).stdout


def test_archived_codex_sessions_are_scanned(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    d = env.home / ".codex" / "archived_sessions"
    d.mkdir(parents=True)
    (d / "r.jsonl").write_text(json.dumps({"cwd": str(env.other), "cmd": f"ls {p}"}) + "\n")
    assert env.rows() == {str(p): "SHARED"}


def test_unreadable_codex_session_is_reported(env):
    d = env.home / ".codex" / "sessions"
    d.mkdir(parents=True)
    (d / "r.jsonl.zst").write_bytes(b"garbage")
    assert "UNVERIFIED" in env.run().stdout


@pytest.mark.parametrize("form", ["${{TMPDIR%/}}/{n}", '"$TMPDIR"/{n}', "$TMPDIR/{n}", "${{TMPDIR:-/tmp}}/{n}"])
def test_tmpdir_forms(env, form):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    env.session(env.other, "ls " + form.format(n="evidence"))
    assert env.rows() == {str(p): "SHARED"}


def test_project_scratch_shared_by_name_collision(env):
    a, b = env.add("가나"), env.add("다라")
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(a))
    assert slug == re.sub(r"[^A-Za-z0-9]", "-", str(b))
    p = env.temp(f"claude-501/{slug}")
    assert env.rows(wt=a) == {str(p): "SHARED"}


def test_rewritten_file_in_an_old_directory_is_listed(env):
    p = env.temp("evidence")
    os.utime(p, (1, 1))
    env.session(env.target, f"ls {p}")
    assert env.rows() == {str(p): "OWNED"}


def test_shared_tool_directories_are_ignored(env):
    for n in ("pytest-of-me", "tmux-501"):
        env.session(env.target, f"ls {env.temp(n)}")
    assert env.rows() == {}


@pytest.mark.skipif(not shutil.which("lsof"), reason="lsof 없음")
def test_open_file_is_busy(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    with (p / "a.png").open():
        assert env.rows() == {str(p): "BUSY"}


# --- 재리뷰에서 재현된 오판 사례 ---


def test_log_older_than_the_worktree_still_counts_against_owned(env):
    p = env.temp("evidence")
    env.session(env.main, f"ls {p}")
    for f in env.home.rglob("*.jsonl"):
        os.utime(f, (1, 1))
    env.session(env.target, f"ls {p}")
    assert env.rows() == {str(p): "NAME"}


@pytest.mark.parametrize("form", [
    "file://{t}/ev/index.html", "\x1b[32m{t}/ev", "{t}/{{ev,foo}}", '{t}/"ev"',
    "cd {t} && server --data ev", "{t}/EV",
])
def test_unusual_spelling_elsewhere_prevents_owned(env, form):
    p = env.temp("ev")
    env.session(env.target, f"ls {p}")
    env.session(env.other, form.format(t=env.tmp))
    assert env.rows()[str(p)] in ("SHARED", "NAME")


def test_unicode_composition_elsewhere_prevents_owned(env):
    p = env.temp(unicodedata.normalize("NFD", "증거"))
    env.session(env.target, f"ls {p}")
    env.session(env.other, unicodedata.normalize("NFC", f"ls {p}"))
    assert "OWNED" not in env.rows().values()


@pytest.mark.parametrize("form", [
    "$(git rev-parse --show-toplevel){t}/ev", "scp a host:{t}/ev", "ls {t}/ev(1)", "ls {t}/ev,v2",
])
def test_mention_of_a_different_path_is_not_owned(env, form):
    env.temp("ev"), env.temp("ev(1)"), env.temp("ev,v2")
    env.session(env.target, form.format(t=env.tmp))
    assert "OWNED" not in env.rows().values()


def test_nested_cwd_does_not_hide_a_live_user(env):
    p = env.temp("evidence")
    env.session(env.target, f"ls {p}")
    f = next(env.home.rglob("*.jsonl")).parent.parent / "x" / "s.jsonl"
    f.parent.mkdir()
    rec = {"cwd": str(env.other), "text": f"ls {p}", "input": {"cwd": "/nonexistent/dir"}}
    f.write_text(json.dumps(rec) + "\n")
    assert env.rows() == {str(p): "SHARED"}


def test_subagent_looking_during_an_audit_is_not_use(env):
    p = env.temp("issue66-x")
    d = env.home / ".claude" / "projects" / "p"
    (d / "s1" / "subagents").mkdir(parents=True)
    log = lambda ts, text: json.dumps({"cwd": str(env.target), "timestamp": ts, "text": text}) + "\n"
    (d / "s1.jsonl").write_text(log("2026-01-01T00:00:00Z", "hi") + log("2026-01-02T00:00:00Z", "temp_leftovers.py"))
    sub = d / "s1" / "subagents" / "a.jsonl"
    sub.write_text(log("2026-01-03T00:00:00Z", f"ls {p}"))
    assert env.rows() == {str(p): "NAME"}
    sub.write_text(log("2026-01-01T12:00:00Z", f"ls {p}"))
    assert env.rows() == {str(p): "OWNED"}


@pytest.mark.skipif(not shutil.which("lsof"), reason="lsof 없음")
def test_busy_works_without_a_utf8_locale(env):
    p = env.temp("증거")
    env.session(env.target, f"ls {p}")
    with (p / "a.png").open():
        r = env.run(LC_ALL="C", LANG="C", PYTHONUTF8="1")
    assert r.stdout.startswith("BUSY"), r.stdout


def test_dropped_names_and_roots_leave_a_trace(env):
    a, b = env.temp("codex-review-66"), env.temp("tmux-501")
    root = env.base / "claude-evidence"
    root.mkdir()
    env.session(env.target, f"ls {a} {b}")
    out = env.run("--root", str(root)).stdout
    assert f"\t{a}\t" in out and f"though used here: {b}" in out and str(root) in out


@pytest.mark.parametrize("start,text,old", [
    ("target", "cd {t} && server --data ev", False),
    ("gone", "cd {t} && server --data ev", False),
    ("gone", "ls {t}/ev", True),
])
def test_session_that_moved_to_another_live_directory(env, start, text, old):
    p = env.temp("ev")
    first = env.target if start == "target" else env.base / "gone"
    env.session(first, "start", sid="moved")
    env.session(first, text.format(t=env.tmp), sid="moved", cwd=env.main)
    if old:
        for f in env.home.rglob("moved.jsonl"):
            os.utime(f, (1, 1))
    env.session(env.target, f"ls {p}")
    assert env.rows() == {str(p): "NAME"}
