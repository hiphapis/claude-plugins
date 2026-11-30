"""common-rules 룰 카탈로그(rules.md)의 버전·ID 규약 검사.

스킬은 재실행 때 `(vN 변경|추가|삭제)` 표시와 룰 ID 주석으로 "새로 바뀐 룰만" 다시 대조한다.
그래서 버전 표기, 변경 표시, ID 참조가 어긋나면 이미 적용한 리포에서 룰이 조용히 누락된다.
"""

from __future__ import annotations

import re
from collections import defaultdict

import pytest

from conftest import PLUGINS_DIR, load_json, read, strip_code

PLUGIN = PLUGINS_DIR / "common-rules"
SKILL_DIR = PLUGIN / "skills" / "common-rules"
RULES_MD = SKILL_DIR / "references" / "rules.md"
RULES = read(RULES_MD)

ALLOWED_TAGS = {"gh", "vault", "ko", "personal", "outward"}
HEADING = re.compile(
    r"^### (?P<id>R-(?P<cat>[A-Z]+)-(?P<num>\d{2})) (?P<title>.+?) (?P<stars>★{1,5})"
    r"(?P<tags>(?: \[[a-z]+\])*)"
    # 추가된 뒤 바뀐 룰은 추가 버전을 남긴다: (v9 추가, v21 변경)
    r"(?: \((?:v(?P<added>\d+) 추가, (?=v\d+ 변경))?v(?P<ver>\d+) (?P<kind>변경|추가|삭제)\))?$"
)
# R-ROLE-06~08·10·11, R-BASE-01～03·08 같은 묶음 표기도 개별 ID로 풀어낸다
ID_GROUP = re.compile(r"R-([A-Z]+)-(\d{2})((?:[~～·]\d{2})*)")

HEADER_VERSION = int(re.search(r"^- 버전: \*\*v(\d+)\*\*", RULES, re.M).group(1))
HISTORY = RULES.split("## 변경 이력", 1)[1]
HISTORY_ENTRIES = {
    int(m.group(1)): m.group(2)
    for m in re.finditer(r"^- v(\d+) \([\d-]+\): (.*)$", HISTORY, re.M)
}


def _rule_headings() -> list[re.Match]:
    return [HEADING.match(l) for l in RULES.splitlines() if l.startswith("### R-")]


def expand_ids(text: str) -> set[str]:
    ids = set()
    for cat, first, tail in ID_GROUP.findall(text):
        nums = [int(first)]
        for sep, n in re.findall(r"([~～·])(\d{2})", tail):
            n = int(n)
            nums.extend(range(nums[-1] + 1, n + 1) if sep in "~～" else [n])
        ids.update(f"R-{cat}-{n:02d}" for n in nums)
    return ids


DEFINED = [m.group("id") for m in _rule_headings() if m]
DELETED = {m.group("id") for m in _rule_headings() if m and m.group("kind") == "삭제"}
LIVE = set(DEFINED) - DELETED
EVALS_DIR = SKILL_DIR / "evals"


def test_every_rule_heading_follows_format():
    bad = [l for l in RULES.splitlines() if l.startswith("### R-") and not HEADING.match(l)]
    assert not bad, f"형식(### ID 제목 ★ [태그] (vN 변경|추가|삭제))을 벗어난 헤딩: {bad}"


def test_rule_ids_are_unique():
    dupes = {i for i in DEFINED if DEFINED.count(i) > 1}
    assert not dupes, f"중복된 룰 ID: {dupes}"


def test_rule_numbers_have_no_gaps_per_category():
    """새 룰은 범주의 다음 번호를 쓰고 번호를 다시 매기지 않는다(SKILL.md 유지보수 절)."""
    by_cat = defaultdict(list)
    for m in _rule_headings():
        by_cat[m.group("cat")].append(int(m.group("num")))
    for cat, nums in by_cat.items():
        assert sorted(nums) == list(range(1, max(nums) + 1)), f"R-{cat} 번호에 빈 곳이 있다: {sorted(nums)}"


def test_rule_tags_are_known():
    for m in _rule_headings():
        tags = set(re.findall(r"\[([a-z]+)\]", m.group("tags")))
        assert tags <= ALLOWED_TAGS, f"{m.group('id')}에 정의되지 않은 태그: {tags - ALLOWED_TAGS}"


def test_each_rule_has_rule_and_reason():
    blocks = re.split(r"^(?=### R-)", RULES.split("## 변경 이력")[0], flags=re.M)[1:]
    for block in blocks:
        rid = block.split()[1]
        assert re.search(r"^- 룰: \S", block, re.M), f"{rid}에 '- 룰:' 줄이 없다"
        assert re.search(r"^- 이유: \S", block, re.M), f"{rid}에 '- 이유:' 줄이 없다"


def test_rules_sit_under_matching_section_and_toc():
    toc = dict(re.findall(r"^(\d+)\. .+ \(R-([A-Z]+)\)$", RULES, re.M))
    sections = re.findall(r"^## (\d+)\. ", RULES, re.M)
    assert sorted(toc, key=int) == sections, "목차와 '## N.' 절이 일치하지 않는다"

    current = None
    for line in RULES.splitlines():
        if m := re.match(r"^## (\d+)\. ", line):
            current = toc[m.group(1)]
        elif m := HEADING.match(line):
            assert m.group("cat") == current, f"{m.group('id')}가 R-{current} 절 안에 있다"


# ---- 버전 규약 ----


def test_plugin_version_tracks_catalog_version():
    """관례: plugin.json 0.N.0 ↔ rules.md vN (지금까지 모든 버전업이 둘을 함께 올렸다)."""
    version = load_json(PLUGIN / ".claude-plugin" / "plugin.json")["version"]
    assert version == f"0.{HEADER_VERSION}.0", (
        f"rules.md는 v{HEADER_VERSION}인데 plugin.json은 {version}이다 — "
        "한쪽만 올리면 설치된 플러그인이 갱신되지 않거나 적용 기록 버전이 어긋난다"
    )


@pytest.mark.parametrize("readme", sorted(PLUGIN.glob("README*.md")), ids=lambda p: p.name)
def test_readme_states_current_version(readme):
    """README의 현재 버전 표기가 버전업 때 낡지 않게 한다."""
    text = read(readme)
    assert f"0.{HEADER_VERSION}.0" in text, f"{readme.name}에 현재 버전 0.{HEADER_VERSION}.0이 없다"
    assert f"v{HEADER_VERSION}," in text, f"{readme.name}에 룰 카탈로그 v{HEADER_VERSION} 표기가 없다"


def test_history_is_complete_and_matches_header():
    assert max(HISTORY_ENTRIES) == HEADER_VERSION, "변경 이력의 최신 버전이 머리 버전과 다르다"
    assert sorted(HISTORY_ENTRIES) == list(range(1, HEADER_VERSION + 1)), "변경 이력에 빠진 버전이 있다"


@pytest.mark.parametrize(
    "m", [m for m in _rule_headings() if m.group("ver")], ids=lambda m: m.group("id")
)
def test_version_tag_is_backed_by_history(m):
    ver = int(m.group("ver"))
    assert ver <= HEADER_VERSION, f"{m.group('id')}의 (v{ver})가 현재 버전보다 크다"
    assert m.group("id") in expand_ids(HISTORY_ENTRIES[ver]), (
        f"{m.group('id')}에 (v{ver} {m.group('kind')})가 붙었는데 변경 이력 v{ver}에 언급이 없다"
    )
    if m.group("added"):
        added = int(m.group("added"))
        assert added < ver, f"{m.group('id')}의 추가 버전 v{added}가 변경 버전 v{ver}보다 작지 않다"
        assert m.group("id") in expand_ids(HISTORY_ENTRIES[added]), (
            f"{m.group('id')}에 (v{added} 추가)가 붙었는데 변경 이력 v{added}에 언급이 없다"
        )


def test_rules_added_after_v1_keep_their_added_version():
    """변경 이력에 '추가'로 적힌 룰은 뒤에 바뀌어도 제목에 추가 버전이 남아야 한다.

    추가 버전이 사라지면 그보다 낮은 버전을 적용한 리포에서 새 룰이 '바뀐 룰'로 분류돼
    추가되지 않고 미결정(누락)으로 남는다.
    """
    added_in = {}
    for ver, entry in HISTORY_ENTRIES.items():
        for part in re.findall(r"((?:R-[A-Z]+-\d{2}(?:[~～·]\d{2})*(?:[·,] ?)?)+) 추가", entry):
            for rid in expand_ids(part):
                added_in[rid] = min(ver, added_in.get(rid, ver))
    assert added_in, "변경 이력에서 추가된 룰을 하나도 찾지 못했다"
    for m in _rule_headings():
        rid = m.group("id")
        if rid not in added_in or rid in DELETED:
            continue
        shown = int(m.group("added") or (m.group("ver") if m.group("kind") == "추가" else 0))
        assert shown == added_in[rid], (
            f"{rid}는 v{added_in[rid]}에서 추가됐는데 제목에 추가 버전이 없거나 다르다"
        )


def test_current_version_has_tagged_rules():
    """버전을 올렸으면 바뀐 룰에 (vN …) 표시가 있어야 재적용 때 대조 대상이 된다."""
    tagged = {m.group("id") for m in _rule_headings() if m.group("ver") == str(HEADER_VERSION)}
    assert tagged, f"v{HEADER_VERSION}으로 표시된 룰이 하나도 없다"
    assert tagged <= expand_ids(HISTORY_ENTRIES[HEADER_VERSION])


# ---- 룰 ID 참조 ----


def _id_reference_sources():
    yield RULES_MD
    yield SKILL_DIR / "SKILL.md"
    yield from sorted((SKILL_DIR / "references").glob("*.md"))
    yield from sorted((SKILL_DIR / "evals").rglob("*.md"))
    yield from sorted(PLUGIN.glob("README*.md"))


@pytest.mark.parametrize("src", sorted(set(_id_reference_sources())), ids=lambda p: str(p.relative_to(PLUGIN)))
def test_referenced_rule_ids_exist(src):
    text = read(src)
    if src == RULES_MD:
        # 변경 이력은 삭제된 룰도 적는다. 삭제된 룰의 헤딩은 정의 자체라 참조로 세지 않는다.
        body, history = text.split("## 변경 이력", 1)
        body = "\n".join(l for l in body.splitlines() if not l.startswith("### R-"))
        unknown = sorted((expand_ids(body) - LIVE) | (expand_ids(history) - set(DEFINED)))
    elif EVALS_DIR in src.parents:
        # evals는 과거 리포 상태(삭제 전 룰을 적용한 리포)를 재현하는 자료라 삭제된 ID도 적는다
        unknown = sorted(expand_ids(text) - set(DEFINED))
    else:
        unknown = sorted(expand_ids(text) - LIVE)
    assert not unknown, f"정의되지 않은 룰 ID를 참조한다: {unknown}"


def test_tool_dependency_table_names_existing_rules():
    table = [l for l in RULES.split("## 목차")[0].splitlines() if l.strip().startswith("| ")]
    assert len(table) >= 3, "도구 의존 표를 찾지 못했다"
    referenced = expand_ids("\n".join(table))
    assert referenced, "도구 의존 표에서 룰 ID를 하나도 찾지 못했다"
    assert referenced <= LIVE


def test_expand_ids_handles_grouped_notation():
    assert expand_ids("R-ROLE-06~08·10·11") == {
        "R-ROLE-06", "R-ROLE-07", "R-ROLE-08", "R-ROLE-10", "R-ROLE-11"
    }
    assert expand_ids("R-BASE-01～03·08") == {"R-BASE-01", "R-BASE-02", "R-BASE-03", "R-BASE-08"}


def test_deleted_rule_body_is_only_tombstone_and_reason():
    """`(vN 삭제)` 룰의 블록에는 헤딩, '- 룰: 삭제됨.', '- 이유:' 세 줄만 둔다."""
    lines = RULES.split("## 변경 이력")[0].splitlines()
    for i, line in enumerate(lines):
        m = HEADING.match(line)
        if not (m and m.group("id") in DELETED):
            continue
        body = []
        for nxt in lines[i + 1 :]:
            if nxt.startswith(("### R-", "## ", "---")):
                break
            if nxt.strip():
                body.append(nxt)
        rid = m.group("id")
        assert len(body) == 2 and body[0].startswith("- 룰: 삭제됨.") and body[1].startswith("- 이유:"), (
            f"삭제된 {rid}의 본문은 '- 룰: 삭제됨.'과 '- 이유:' 두 줄뿐이어야 한다: {body}"
        )


@pytest.mark.parametrize("src", sorted(set(_id_reference_sources())), ids=lambda p: str(p.relative_to(PLUGIN)))
def test_deleted_rule_ids_are_not_referenced_by_live_text(src):
    """삭제된 룰 ID를 가리키는 곳이 있으면 리포에 없는 룰을 참조하게 된다(변경 이력과 그 룰 자신의 블록은 제외)."""
    if EVALS_DIR in src.parents:
        return  # 과거 리포 상태를 재현하는 자료라 삭제된 룰을 일부러 적는다
    text = read(src)
    if src == RULES_MD:
        text = text.split("## 변경 이력")[0]
    refs = defaultdict(list)
    current = None
    for line in text.splitlines():
        if src == RULES_MD:
            if m := HEADING.match(line):
                current = m.group("id")
            elif line.startswith("## "):
                current = None
        for rid in expand_ids(line) & DELETED:
            if rid != current:
                refs[rid].append(line.strip()[:60])
    assert not refs, f"삭제된 룰을 참조하는 줄: {dict(refs)}"


# ---- 강조 표현과 하네스 강제 (v20) ----

# R-DOC-12가 규칙 문서에 쓰지 말라고 한 강조 표현. 카탈로그의 룰 문장은 리포에 복사되므로 먼저 지킨다.
STRESS = re.compile(r"반드시|절대(?!\s*경로)|무조건|IMPORTANT|[!！]")
# 굵은 글씨는 용어를 정의하는 룰에서만 쓴다: 경로 이름(R-ROLE-05), 심각도·분류 이름(R-ORCA-16)
BOLD_TERM_RULES = {"R-ROLE-05", "R-ORCA-16"}


def _rule_sentences() -> dict[str, str]:
    """룰마다 리포에 복사되는 부분('- 룰:'부터 '- 이유:' 앞까지). 삭제된 룰은 뺀다."""
    out = {}
    body = RULES.split("## 변경 이력")[0]
    for block in re.split(r"^(?=### R-)", body, flags=re.M)[1:]:
        rid = block.split()[1]
        m = re.search(r"^- 룰:.*?(?=^- 이유:)", block, re.M | re.S)
        if m and rid in LIVE:
            out[rid] = m.group(0)
    return out


RULE_SENTENCES = _rule_sentences()


def test_rule_sentences_cover_every_live_rule():
    assert set(RULE_SENTENCES) == LIVE


@pytest.mark.parametrize("rid", sorted(RULE_SENTENCES))
def test_rule_sentence_has_no_stress_words(rid):
    """인라인 코드 안의 예시(R-DOC-12가 금지어를 드는 자리, `<!-- -->` 주석 예시)는 검사하지 않는다."""
    found = STRESS.findall(strip_code(RULE_SENTENCES[rid]))
    assert not found, f"{rid} 룰 문장에 강조 표현이 있다: {found} — 조건과 행동을 평서문으로 적는다(R-DOC-12)"


@pytest.mark.parametrize("rid", sorted(set(RULE_SENTENCES) - BOLD_TERM_RULES))
def test_rule_sentence_has_no_bold(rid):
    bold = re.findall(r"\*\*[^*]+\*\*", strip_code(RULE_SENTENCES[rid]))
    assert not bold, (
        f"{rid} 룰 문장에 굵은 글씨가 있다: {bold} — 강조면 걷어 내고, 용어 정의면 BOLD_TERM_RULES에 넣는다"
    )


def test_stress_pattern_catches_what_it_should():
    assert STRESS.search("트레일러를 반드시 붙인다")
    assert STRESS.search("절대 쓰지 않는다")
    assert STRESS.search("하지 않는다!")
    assert not STRESS.search("절대 경로로 적는다")
    assert not STRESS.search(strip_code("`IMPORTANT`, `반드시`는 쓰지 않는다 `<!-- R-GIT-03 -->`"))


def test_gate_hook_rule_uses_git_hook_and_real_commit_content():
    """훅이 명령 문자열이나 스테이지 상태로 범위를 정하면 `git commit -- <경로>`·`commit -a`에서 코드 커밋을 문서 전용으로 오판한다."""
    text = RULE_SENTENCES["R-TEST-11"]
    assert "pre-commit" in text and "core.hooksPath" in text
    assert "git diff --cached --name-only" in text, "훅은 실제로 커밋에 들어가는 파일로 범위를 정해야 한다"
    assert "R-GIT-07" in text, "훅이 강제하는 금지(R-GIT-07)를 가리켜야 한다"


def test_gate_hook_rule_states_claude_hook_blocking_exit_code():
    """Claude Code 훅은 종료 코드 2만 막는다. 이 사실이 빠지면 실패해도 막지 못하는 훅이 만들어진다."""
    text = RULE_SENTENCES["R-TEST-11"]
    assert "종료 코드 2" in text and "종료 코드 1" in text


def test_deny_rule_keeps_prose_ban_and_requires_trial():
    """deny 패턴은 플래그 위치에 따라 걸리지 않을 수 있어, 문장 금지(R-GIT-07)를 대신하지 못하고 시험이 필요하다."""
    text = RULE_SENTENCES["R-GIT-11"]
    assert "permissions.deny" in text and "R-GIT-07" in text and "시험" in text


def test_skill_covers_rules_that_need_state_outside_docs():
    """스킬은 룰 문장만 넣는다. 문서 밖 상태(훅·deny 룰)를 요구하는 룰은 SKILL.md가 점검·보고 대상으로 이름을 들어야 한다."""
    skill = read(SKILL_DIR / "SKILL.md")
    for rid in ("R-TEST-11", "R-GIT-11", "R-DOC-12"):
        assert rid in skill, f"SKILL.md가 {rid}를 다루지 않는다"
    assert ".claude/settings.json" in skill


def test_review_subagent_model_is_pinned_in_one_place():
    """서브에이전트는 모델을 지정하지 않으면 오케스트레이터 세션 모델을 물려받는다(v21). 값은 R-ROLE-04 한 곳에만 둔다."""
    role04 = RULE_SENTENCES["R-ROLE-04"]
    assert "서브에이전트" in role04 and "`opus`" in role04
    for rid in ("R-SPEC-08", "R-DOC-11"):
        text = RULE_SENTENCES[rid]
        assert "세션 기본 모델" not in text, f"{rid}가 검토 모델을 세션 모델에 맡긴다"
        assert "R-ROLE-04의 서브에이전트 설정" in text, f"{rid}가 R-ROLE-04의 설정을 가리키지 않는다"


def test_noop_eval_case_records_current_version():
    """'현재 버전에서 다시 실행하면 바꿀 것이 없다'를 보는 케이스는 적용 기록이 현재 버전이어야 성립한다."""
    record = read(EVALS_DIR / "reapply-current-version-noop" / "files" / "AGENTS.md")
    assert f"- 버전: common-rules v{HEADER_VERSION} (" in record, (
        f"버전을 v{HEADER_VERSION}로 올렸으면 이 케이스의 적용 기록 버전도 함께 올린다"
    )
    assert "미결정" not in record, "미결정 줄이 있으면 다시 판정할 것이 생겨 no-op이 아니다"


# ---- 카탈로그와 다른 문서의 정합성 ----


def test_layout_default_structure_covers_every_rule():
    """layout.md §2 기본 구조에 자리가 없는 룰은 새 리포에서 넣을 파일이 없다(v14까지 7개가 빠져 있었다)."""
    layout = read(SKILL_DIR / "references" / "layout.md")
    block = re.search(r"^```\n(AGENTS\.md.*?)^```", layout, re.M | re.S)
    assert block, "layout.md에서 기본 구조 코드블록을 찾지 못했다"
    tree = block.group(1)
    covered = expand_ids(tree)
    # 'R-ROLE', 'R-GIT'처럼 번호 없이 범주 전체를 가리키는 표기
    for cat in re.findall(r"R-([A-Z]+)\b(?!-\d)", tree):
        covered |= {i for i in LIVE if i.startswith(f"R-{cat}-")}
    missing = sorted(LIVE - covered)
    assert not missing, f"layout.md 기본 구조에 자리가 없는 룰: {missing}"


@pytest.mark.parametrize(
    "doc",
    [RULES_MD, SKILL_DIR / "SKILL.md", SKILL_DIR / "references" / "layout.md", *sorted(PLUGIN.glob("README*.md"))],
    ids=lambda p: p.name,
)
def test_no_ascii_tilde_outside_code(doc):
    """R-DOC-08: 홑틸드 한 쌍은 GFM·Obsidian에서 취소선이 된다. 범위·근사는 전각 ～로 쓴다."""
    bad = [line for line in strip_code(read(doc)).splitlines() if "~" in line]
    assert not bad, f"코드 밖에 ASCII 틸드가 있다: {bad}"
