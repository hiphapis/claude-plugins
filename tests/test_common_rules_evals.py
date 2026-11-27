"""common-rules eval 케이스의 구조 검사와 scaffold 스크립트 실제 실행.

LLM 채점(`claude plugin eval`)은 비용이 들어 이 스위트에서 돌리지 않는다.
여기서는 eval이 돌기 전에 깨질 수 있는 부분 — 케이스 정의, 입력 파일, scaffold — 을 확인한다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from conftest import PLUGINS_DIR, read, split_frontmatter

EVALS = PLUGINS_DIR / "common-rules" / "skills" / "common-rules" / "evals"
# .omc/ 같은 도구 작업 폴더(gitignore 대상)는 케이스가 아니다
CASES = sorted(p for p in EVALS.iterdir() if p.is_dir() and not p.name.startswith("."))

# claude plugin eval(2.1.332)의 케이스 스키마가 받는 grader 타입. `code` 타입은 없다.
GRADER_TYPES = {"regex", "tool_order", "tool_used", "file_exists", "llm", "baseline"}

# scaffold가 일부러 만드는 상태. 스킬의 사전 점검(미커밋 변경이면 중단)과
# 출처 표시 확인(공통 룰을 적용한 커밋의 diff를 봄)은 이런 리포가 있어야 검사할 수 있다.
DIRTY_AFTER_SCAFFOLD = {"dirty-worktree-stops": {"README.md"}}  # 케이스 → 미커밋 변경이 있어야 하는 파일
COMMITS_AFTER_SCAFFOLD = {"reapply-pre-v15-provenance": 2}  # 케이스 → 커밋 수(기본 1)


def _case_field(case_dir, key):
    m = re.search(rf"^\s*{key}:\s*(.+)$", read(case_dir / "case.yaml"), re.M)
    return m.group(1).strip().strip('"') if m else None


def _input_files(case_dir) -> list[str]:
    m = re.search(r"^Input files:\s*(.+)$", read(case_dir / "prompt.md"), re.M)
    return [f.strip() for f in m.group(1).split(",")] if m else []


def test_there_are_eval_cases():
    assert CASES


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_case_definition(case):
    assert _case_field(case, "schema_version")
    assert _case_field(case, "name") == case.name, "case.yaml의 name은 폴더 이름과 같아야 한다"
    assert _case_field(case, "expected_outcome"), "expected_outcome이 없다"
    script = case / _case_field(case, "scaffold_script")
    assert script.is_file(), f"scaffold 스크립트가 없다: {script.name}"
    assert os.access(script, os.X_OK), f"scaffold 스크립트에 실행 권한이 없다: {script.name}"


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_prompt_and_inputs(case):
    meta, body = split_frontmatter(read(case / "prompt.md"))
    assert meta.get("allowed_tools"), "prompt.md에 allowed_tools가 없다"
    assert "/common-rules" in body, "eval 프롬프트가 스킬을 호출하지 않는다"
    inputs = _input_files(case)
    assert inputs, "prompt.md에 'Input files:' 줄이 없다"
    missing = [f for f in inputs if not (case / "files" / f).is_file()]
    assert not missing, f"files/에 없는 입력 파일: {missing}"


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_graders(case):
    graders = sorted((case / "graders").glob("*.md"))
    assert graders, "grader가 하나도 없다"
    for g in graders:
        meta, body = split_frontmatter(read(g))
        assert meta.get("type") in GRADER_TYPES, f"{g.name}: type이 없거나 알 수 없다"
        assert float(meta.get("weight", "0")) > 0, f"{g.name}: weight가 0 이하다"
        assert body.strip(), f"{g.name}: 채점 기준 본문이 비어 있다"


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_scaffold_builds_clean_repo(case, tmp_path):
    """scaffold를 빈 폴더에서 실제로 돌려, 스킬의 사전 점검(깨끗한 git 리포)을 통과하는 상태가 되는지 본다."""
    script = case / _case_field(case, "scaffold_script")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["bash", str(script)], cwd=tmp_path, env=env, check=True, capture_output=True)

    git = lambda *a: subprocess.run(  # noqa: E731
        ["git", *a], cwd=tmp_path, env=env, check=True, capture_output=True
    ).stdout

    # 입력 파일은 HEAD에 files/ 그대로 커밋돼 있어야 한다(작업 트리가 아니라 커밋된 내용으로 비교)
    for f in _input_files(case):
        assert git("show", f"HEAD:{f}") == (case / "files" / f).read_bytes(), f"{f}가 그대로 커밋되지 않았다"

    dirty = {line[3:] for line in git("status", "--porcelain").decode().splitlines()}
    expected_dirty = DIRTY_AFTER_SCAFFOLD.get(case.name, set())
    assert dirty == expected_dirty, f"scaffold 뒤 미커밋 변경이 기대와 다르다: {dirty} != {expected_dirty}"

    commits = len(git("log", "--oneline").decode().splitlines())
    expected_commits = COMMITS_AFTER_SCAFFOLD.get(case.name, 1)
    assert commits == expected_commits, f"커밋 수가 {expected_commits}이어야 한다: {commits}"
    tracked = set(git("ls-files").decode().split())
    assert set(_input_files(case)) <= tracked, "입력 파일이 커밋되지 않았다"


def test_special_scaffold_cases_exist():
    """위 예외 표가 지워진 케이스를 가리키지 않게 한다."""
    names = {c.name for c in CASES}
    assert set(DIRTY_AFTER_SCAFFOLD) | set(COMMITS_AFTER_SCAFFOLD) <= names


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
def test_provenance_case_history_separates_user_and_skill_sentences(tmp_path):
    """출처 표시 케이스는 '공통 룰을 적용한 커밋'의 diff로 사용자 문장과 스킬 문장이 갈려야 성립한다."""
    case = EVALS / "reapply-pre-v15-provenance"
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["bash", str(case / "place-files.sh")], cwd=tmp_path, env=env, check=True, capture_output=True)
    diff = subprocess.run(
        ["git", "show", "HEAD", "--", "docs/rules/workflow.md"],
        cwd=tmp_path, env=env, check=True, capture_output=True, text=True,
    ).stdout
    removed = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
    added = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    # 사용자 문장: 적용 커밋에서 주석만 붙었다(- 줄에도 있다)
    for rid, phrase in (("R-ORCA-11", "main을 병합한 직후"), ("R-GIT-03", "`git add .`는 쓰지 않는다")):
        assert any(phrase in l for l in removed), f"{rid} 사용자 문장이 적용 전 커밋에 없다"
        assert any(phrase in l and f"<!-- {rid} -->" in l for l in added)
    # 스킬 문장: 적용 커밋에서 새로 들어왔다(+ 줄에만 있다)
    for rid in ("R-ORCA-01", "R-TEST-01"):
        assert any(f"<!-- {rid} -->" in l for l in added)
        assert not any(rid in l for l in removed)
    record = (case / "files" / "AGENTS.md").read_text(encoding="utf-8")
    assert "common-rules v14" in record and "출처 표시" not in record, "v15 이전 적용 기록이어야 한다"
