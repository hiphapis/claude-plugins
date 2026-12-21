"""common-rules eval 케이스의 구조 검사와 scaffold 스크립트 실제 실행.

LLM 채점(`claude plugin eval`)은 비용이 들어 이 스위트에서 돌리지 않는다.
여기서는 eval이 돌기 전에 깨질 수 있는 부분 — 케이스 정의, 입력 파일, scaffold — 을 확인한다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from conftest import PLUGINS_DIR, read, split_frontmatter

PLUGIN = PLUGINS_DIR / "common-rules"
EVALS = PLUGIN / "skills" / "common-rules" / "evals"
HOOK = PLUGIN / "hooks" / "session_start.py"
# .omc/ 같은 도구 작업 폴더(gitignore 대상)는 케이스가 아니다
CASES = sorted(p for p in EVALS.iterdir() if p.is_dir() and not p.name.startswith("."))

# claude plugin eval(2.1.332)의 케이스 스키마가 받는 grader 타입. `code` 타입은 없다.
GRADER_TYPES = {"regex", "tool_order", "tool_used", "file_exists", "llm", "baseline"}

# scaffold가 만드는 커밋 수(기본 1). 마이그레이션은 '공통 룰을 적용한 커밋'의 diff로 출처를 가리므로
# 적용 전 커밋과 적용 커밋이 따로 있어야 한다.
COMMITS_AFTER_SCAFFOLD = {"migrate-legacy-repo": 2}


def _case_field(case_dir, key):
    m = re.search(rf"^\s*{key}:\s*(.+)$", read(case_dir / "case.yaml"), re.M)
    return m.group(1).strip().strip('"') if m else None


def _input_files(case_dir) -> list[str]:
    m = re.search(r"^Input files:\s*(.+)$", read(case_dir / "prompt.md"), re.M)
    return [f.strip() for f in m.group(1).split(",")] if m else []


def _env():
    return {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _scaffold(case, cwd):
    script = case / _case_field(case, "scaffold_script")
    subprocess.run(["bash", str(script)], cwd=cwd, env=_env(), check=True, capture_output=True)


def _git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, env=_env(), check=True, capture_output=True, text=True).stdout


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
        if meta["type"] == "regex":
            re.compile(body.strip())  # 패턴이 깨져 있으면 채점이 늘 실패한다


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_scaffold_builds_clean_repo(case, tmp_path):
    """scaffold를 빈 폴더에서 실제로 돌려, 깨끗한 git 리포가 되는지 본다."""
    _scaffold(case, tmp_path)
    # 입력 파일은 HEAD에 files/ 그대로 커밋돼 있어야 한다(작업 트리가 아니라 커밋된 내용으로 비교)
    for f in _input_files(case):
        shown = subprocess.run(["git", "show", f"HEAD:{f}"], cwd=tmp_path, env=_env(), check=True, capture_output=True)
        assert shown.stdout == (case / "files" / f).read_bytes(), f"{f}가 그대로 커밋되지 않았다"
    assert _git(tmp_path, "status", "--porcelain") == "", "scaffold 뒤에 미커밋 변경이 있다"
    commits = len(_git(tmp_path, "log", "--oneline").splitlines())
    expected = COMMITS_AFTER_SCAFFOLD.get(case.name, 1)
    assert commits == expected, f"커밋 수가 {expected}이어야 한다: {commits}"


def test_special_scaffold_cases_exist():
    """위 예외 표가 지워진 케이스를 가리키지 않게 한다."""
    assert set(COMMITS_AFTER_SCAFFOLD) <= {c.name for c in CASES}


# ---- 마이그레이션 케이스 ----

MIGRATE = EVALS / "migrate-legacy-repo"


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
def test_migration_case_is_a_legacy_repo_for_the_hook(tmp_path):
    """훅이 옛 방식으로 판정해야 마이그레이션이 시작된다. 설정 파일은 임시 HOME에 두어 실제 것을 읽지 않는다."""
    _scaffold(MIGRATE, tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    r = subprocess.run(
        [sys.executable, str(HOOK), "status", str(tmp_path)],
        env={**_env(), "HOME": str(home)}, check=True, capture_output=True, text=True,
    )
    status = json.loads(r.stdout)
    assert status["hook"] == "legacy"
    assert status["legacy_evidence"] == ["docs/meta/common-rules-log.md"]
    assert status["tags"]["vault"]["judged"] is True, "[vault]가 판정으로 켜져야 기록의 '해당 없음'을 tags로 옮기는지 볼 수 있다"


@pytest.mark.skipif(shutil.which("git") is None, reason="git이 없다")
def test_migration_case_history_separates_user_and_skill_sentences(tmp_path):
    """스킬 문장과 사용자 문장은 '공통 룰을 적용한 커밋'의 diff로 갈려야 한다(migration.md 1단계·3단계)."""
    _scaffold(MIGRATE, tmp_path)
    diff = _git(tmp_path, "show", "HEAD", "--", "docs/rules/workflow.md")
    removed = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
    added = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    # 사용자 문장: 적용 커밋에서 주석만 붙었다(- 줄에도 있다)
    assert any("`git add .`는 쓰지 않고" in l for l in removed)
    assert any("`git add .`는 쓰지 않고" in l and "<!-- R-GIT-03 기존 -->" in l for l in added)
    # 스킬 문장과 하위 불릿: 적용 커밋에서 새로 들어왔다(+ 줄에만 있다)
    for phrase in ("<!-- R-GIT-02(일부) -->", "<!-- R-GIT-04 -->", "<!-- R-TEST-02 -->", "게이트 출력은 요약하지 않고"):
        assert any(phrase in l for l in added) and not any(phrase in l for l in removed), phrase
    # 스킬이 통째로 만든 파일
    created = _git(tmp_path, "log", "--diff-filter=A", "--format=%s", "--", "docs/rules/testing.md").strip()
    assert created == "docs: 공통 룰 적용 (common-rules v29)"
    record = read(MIGRATE / "files" / "docs" / "meta" / "common-rules-log.md")
    assert "출처 표시: 확인함" in record


def test_migration_case_record_lines_are_all_handled_without_questions():
    """요청에 적힌 결정으로 모든 질문이 풀려야 비대화형 eval에서 스킬이 리포를 고친다.
    기록의 갈래가 묻는 갈래(해당 없음 [ko]·[personal], 재확인, 미결정(삭제), 리포가 만든 갈래)면 이 케이스는 '고치지 않고 멈춤'이 된다."""
    record = read(MIGRATE / "files" / "docs" / "meta" / "common-rules-log.md")
    kinds = re.findall(r"^- ([^:]+):", record, re.M)
    allowed = {"버전", "출처 표시", "해당 없음", "미결정(전제)", "조정", "제외(outward)", "제외(도구)", "미결정(충돌)", "미결정(outward)"}
    assert set(kinds) <= allowed, set(kinds) - allowed
    assert "[ko]" not in record and "[personal]" not in record
    prompt = read(MIGRATE / "prompt.md")
    assert "같은 내용인 내 문장은 모두 남겨" in prompt and "리포 문장을 남기는 쪽" in prompt
    assert "설정 파일" in prompt and "쓰지 말고" in prompt, "eval이 실제 홈의 설정 파일을 쓰지 않게 막는다"
