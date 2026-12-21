"""common-rules 룰 카탈로그(rules/*.md, CHANGELOG.md)의 묶음·버전·ID 규약 검사.

룰 본문은 시점별 묶음 파일로 나뉘어 있고 훅이 세션에 넣는다(docs/plans/2026-12-11-common-rules-auto-load.md).
묶음 구성, ID 참조, 변경 이력이 어긋나면 룰이 조용히 빠지거나 없는 룰을 가리키게 된다.
"""

from __future__ import annotations

import re
from collections import defaultdict

import pytest

from conftest import PLUGINS_DIR, load_json, read, strip_code

PLUGIN = PLUGINS_DIR / "common-rules"
SKILL_DIR = PLUGIN / "skills" / "common-rules"
RULES_DIR = PLUGIN / "rules"
CHANGELOG_MD = PLUGIN / "CHANGELOG.md"
# 카탈로그의 표시 규칙과 도구 의존 표. 스킬을 다시 쓸 때 스킬 쪽으로 옮긴다.
CATALOG_NOTES = SKILL_DIR / "references" / "rules.md"
ALWAYS = "00-always.md"
BUNDLE_LIMIT = 9000  # 훅 출력 상한 10,000자에서 여유를 둔 값. 묶음 하나가 넘으면 나눈다.
RELATED_HEADING = "## 다른 묶음의 관련 룰"


def _load_bundle(path) -> tuple[dict[str, str], str]:
    """묶음 파일의 머리(`키: 값` 줄)와 룰 본문. 훅이 표준 라이브러리만으로 읽으므로 YAML 문법에 기대지 않는다.
    끝의 「다른 묶음의 관련 룰」 절은 룰이 아니므로 본문에서 떼어 RELATED에 따로 둔다."""
    text = read(path)
    assert text.startswith("---\n"), f"{path.name}이 머리(---)로 시작하지 않는다"
    head, sep, body = text[4:].partition("\n---\n")
    assert sep, f"{path.name}의 머리가 닫히지 않았다"
    meta = dict(line.split(": ", 1) for line in head.splitlines())
    body, _, related = body.partition("\n" + RELATED_HEADING + "\n")
    RELATED[path.name] = related.strip()
    return meta, body.rstrip("\n") + "\n"


RELATED: dict[str, str] = {}


BUNDLE_FILES = sorted(RULES_DIR.glob("*.md"))
BUNDLES = {p.name: _load_bundle(p) for p in BUNDLE_FILES}
RULES = "\n".join(body for _, body in BUNDLES.values())

ALLOWED_TAGS = {"gh", "vault", "ko", "personal", "outward"}
# 제목 끝에 버전 표시를 두지 않는다. 언제 바뀌었는지는 CHANGELOG.md에만 적는다.
HEADING = re.compile(
    r"^### (?P<id>R-(?P<cat>[A-Z]+)-(?P<num>\d{2})) (?P<title>.+?) (?P<stars>★{1,5})"
    r"(?P<tags>(?: \[[a-z]+\])*)$"
)
# R-ROLE-06~08·10·11, R-BASE-01～03·08 같은 묶음 표기도 개별 ID로 풀어낸다
ID_GROUP = re.compile(r"R-([A-Z]+)-(\d{2})((?:[~～·]\d{2})*)")


def vkey(label) -> tuple[int, int]:
    """버전 표기를 비교할 수 있는 값으로 바꾼다: "33" → (33, 0), "33.1" → (33, 1)."""
    major, _, patch = str(label).partition(".")
    return int(major), int(patch or 0)


def vlabel(key: tuple[int, int]) -> str:
    return f"{key[0]}.{key[1]}" if key[1] else str(key[0])


# 카탈로그 버전은 vN 또는 vN.P다(v33.1부터 P가 생겼다). HEADER_VERSION은 N이고 플러그인 0.N.P의 가운데 숫자와 맞춘다.
HEADER_LABEL = BUNDLES[ALWAYS][0]["version"]
HEADER_KEY = vkey(HEADER_LABEL)
HEADER_VERSION = HEADER_KEY[0]
CHANGELOG = read(CHANGELOG_MD)
HISTORY = CHANGELOG.split("## 버전별 변경", 1)[1]
HISTORY_ENTRIES = {
    vkey(m.group(1)): m.group(2)
    for m in re.finditer(r"^- v(\d+(?:\.\d+)?) \([\d-]+\): (.*)$", HISTORY, re.M)
}
# 지운 룰은 묶음에 헤딩을 남기지 않고 CHANGELOG.md의 표에만 둔다: ID → (지운 버전, 사유)
DELETED_ROWS = {
    m.group(1): (m.group(2), m.group(3))
    for m in re.finditer(
        r"^\| (R-[A-Z]+-\d{2}) \| .+? \| v(\d+(?:\.\d+)?) \| (.+) \|$",
        CHANGELOG.split("## 지운 룰", 1)[1].split("## 버전별 변경", 1)[0],
        re.M,
    )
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
DELETED = set(DELETED_ROWS)
LIVE = set(DEFINED)
EVER = LIVE | DELETED
EVALS_DIR = SKILL_DIR / "evals"


def _added_in() -> dict[str, tuple[int, int]]:
    """변경 이력에 '추가'로 적힌 룰과 그 버전. 이력에 없는 룰은 v1부터 있던 룰이다."""
    out: dict[str, tuple[int, int]] = {}
    for ver, entry in HISTORY_ENTRIES.items():
        for part in re.findall(r"((?:R-[A-Z]+-\d{2}(?:[~～·]\d{2})*(?:[·,] ?)?)+) 추가", entry):
            for rid in expand_ids(part):
                out[rid] = min(ver, out.get(rid, ver))
    return out


ADDED_IN = _added_in()


def test_every_rule_heading_follows_format():
    bad = [l for l in RULES.splitlines() if l.startswith("### R-") and not HEADING.match(l)]
    assert not bad, f"형식(### ID 제목 ★ [태그])을 벗어난 헤딩: {bad} — 제목 끝에 버전 표시를 붙이지 않는다"


def test_rule_ids_are_unique():
    dupes = {i for i in DEFINED if DEFINED.count(i) > 1}
    assert not dupes, f"중복된 룰 ID: {dupes}"


def test_rule_numbers_have_no_gaps_per_category():
    """새 룰은 범주의 다음 번호를 쓰고 번호를 다시 매기지 않는다. 지운 번호는 CHANGELOG.md의 표가 차지한다."""
    by_cat = defaultdict(list)
    for rid in EVER:
        _, cat, num = rid.split("-")
        by_cat[cat].append(int(num))
    for cat, nums in by_cat.items():
        assert sorted(nums) == list(range(1, max(nums) + 1)), f"R-{cat} 번호에 빈 곳이 있다: {sorted(nums)}"


def test_rule_tags_are_known():
    for m in _rule_headings():
        tags = set(re.findall(r"\[([a-z]+)\]", m.group("tags")))
        assert tags <= ALLOWED_TAGS, f"{m.group('id')}에 정의되지 않은 태그: {tags - ALLOWED_TAGS}"


def test_each_rule_has_rule_and_reason():
    blocks = re.split(r"^(?=### R-)", RULES, flags=re.M)[1:]
    for block in blocks:
        rid = block.split()[1]
        assert re.search(r"^- 룰: \S", block, re.M), f"{rid}에 '- 룰:' 줄이 없다"
        assert re.search(r"^- 이유: \S", block, re.M), f"{rid}에 '- 이유:' 줄이 없다"


# ---- 묶음 구성 ----


def _ids_in(name: str) -> list[str]:
    return [m.group("id") for l in BUNDLES[name][1].splitlines() if (m := HEADING.match(l))]


def test_always_bundle_holds_base_rules_and_role_identification():
    """상시 묶음은 훅이 통째로 넣는다. 모든 대화에 적용되는 R-BASE와, 역할을 알기 전에 읽어야 하는 R-ROLE-12만 둔다."""
    expected = {i for i in LIVE if i.startswith("R-BASE-")} | {"R-ROLE-12"}
    assert set(_ids_in(ALWAYS)) == expected
    meta = BUNDLES[ALWAYS][0]
    assert meta["bundle"] == "always"
    assert re.fullmatch(r"\d+(\.\d+)?", meta["version"]), "카탈로그 버전은 상시 묶음의 머리 한 곳에 적는다"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["date"])


@pytest.mark.parametrize("name", [n for n in BUNDLES if n != ALWAYS])
def test_bundle_states_its_name_and_when_to_open(name):
    """훅이 `when` 값으로 트리거 표를 만든다. 값이 없으면 그 묶음을 열 계기가 세션에 전달되지 않는다."""
    meta = BUNDLES[name][0]
    assert set(meta) == {"bundle", "when"}, f"{name}의 머리에는 bundle과 when만 둔다: {sorted(meta)}"
    assert name == f"{name[:2]}-{meta['bundle']}.md", f"{name}의 파일 이름과 bundle 값이 다르다"
    assert meta["when"].strip()
    assert _ids_in(name), f"{name}에 룰이 없다"


def test_bundle_names_are_unique():
    names = [meta["bundle"] for meta, _ in BUNDLES.values()]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("path", BUNDLE_FILES, ids=lambda p: p.name)
def test_bundle_stays_under_size_limit(path):
    size = len(read(path))
    assert size <= BUNDLE_LIMIT, f"{path.name}이 {size}자다 — {BUNDLE_LIMIT}자를 넘으면 묶음을 나눈다"


def test_related_section_points_at_rules_in_other_bundles():
    """묶음 끝의 「다른 묶음의 관련 룰」은 그 시점에 함께 걸리는 다른 묶음의 룰을 ID와 묶음 이름으로 가리킨다.
    룰이 묶음을 옮기거나 지워지면 이 줄이 틀린 곳을 가리키게 된다."""
    home = {rid: meta["bundle"] for name, (meta, _) in BUNDLES.items() for rid in _ids_in(name)}
    assert not RELATED[ALWAYS], "상시 묶음은 훅이 룰 단위로 넣으므로 룰 밖의 절이 세션에 닿지 않는다"
    for name, text in RELATED.items():
        if not text:
            continue
        own = BUNDLES[name][0]["bundle"]
        bullets = [l for l in text.splitlines() if l.startswith("- ")]
        assert bullets and text.splitlines()[0].startswith("이 묶음을 여는 때에"), f"{name}: 절의 첫 줄은 읽는 법이다"
        groups = re.findall(r"((?:R-[A-Z]+-\d+·)*R-[A-Z]+-\d+)(?:, |\()`([a-z-]+)`\)", "\n".join(bullets))
        pointers = [(rid, bundle) for ids, bundle in groups for rid in ids.split("·")]
        assert pointers, f"{name}: 가리키는 룰이 없다"
        for line in bullets:
            for rid in re.findall(r"R-[A-Z]+-\d+", line.split(": ", 1)[1] if ": " in line else line):
                assert any(rid == p[0] for p in pointers), f"{name}: {rid}에 묶음 이름이 붙지 않았다"
        for rid, bundle in pointers:
            assert rid in home, f"{name}: 없는 룰 {rid}"
            assert home[rid] == bundle, f"{name}: {rid}는 `{home[rid]}`에 있는데 `{bundle}`이라고 적혔다"
            assert bundle != own, f"{name}: {rid}는 이 묶음에 있다"


# ---- 버전 규약 ----


def test_plugin_version_tracks_catalog_version():
    """관례: plugin.json 0.N.P ↔ 카탈로그 vN. 1.0.0부터는 대응 규칙이 바뀐다(설계 §13.1). 릴리스할 때 이 검사를 그 규칙으로 고친다."""
    version = load_json(PLUGIN / ".claude-plugin" / "plugin.json")["version"]
    assert re.fullmatch(rf"0\.{HEADER_VERSION}\.\d+", version), (
        f"카탈로그는 v{HEADER_LABEL}인데 plugin.json은 {version}이다 — "
        "한쪽만 올리면 설치된 플러그인이 갱신되지 않거나 적용 기록 버전이 어긋난다"
    )


def test_skill_description_starts_with_catalog_version():
    """사용자 결정(2026-12-07): `/common-rules` 자동완성 목록의 설명에서 버전이 바로 보이게 한다."""
    front = read(SKILL_DIR / "SKILL.md").split("---")[1]
    desc = next(line for line in front.splitlines() if line.startswith("description:"))
    assert desc.startswith(f"description: (v{HEADER_LABEL}) "), "버전을 올릴 때 SKILL.md 설명 첫머리의 버전도 올린다"


@pytest.mark.parametrize("readme", sorted(PLUGIN.glob("README*.md")), ids=lambda p: p.name)
def test_readme_states_current_version(readme):
    """README의 현재 버전 표기가 버전업 때 낡지 않게 한다."""
    text = read(readme)
    version = load_json(PLUGIN / ".claude-plugin" / "plugin.json")["version"]
    assert f"{version}**" in text, f"{readme.name}에 현재 버전 {version}이 없다"
    assert f"v{HEADER_LABEL}," in text, f"{readme.name}에 룰 카탈로그 v{HEADER_LABEL} 표기가 없다"


def test_history_is_complete_and_matches_header():
    assert max(HISTORY_ENTRIES) == HEADER_KEY, "변경 이력의 최신 버전이 머리 버전과 다르다"
    majors = sorted(key[0] for key in HISTORY_ENTRIES if key[1] == 0)
    assert majors == list(range(1, HEADER_VERSION + 1)), "변경 이력에 빠진 버전이 있다"


# ---- 룰 ID 참조 ----


def _id_reference_sources():
    yield from BUNDLE_FILES
    yield CHANGELOG_MD
    yield SKILL_DIR / "SKILL.md"
    yield from sorted((SKILL_DIR / "references").glob("*.md"))
    yield from sorted((SKILL_DIR / "evals").rglob("*.md"))
    yield from sorted(PLUGIN.glob("README*.md"))


@pytest.mark.parametrize("src", sorted(set(_id_reference_sources())), ids=lambda p: str(p.relative_to(PLUGIN)))
def test_referenced_rule_ids_exist(src):
    text = read(src)
    if src == CHANGELOG_MD or EVALS_DIR in src.parents:
        # 변경 이력은 지운 룰도 적는다. evals는 과거 리포 상태(삭제 전 룰을 적용한 리포)를 재현하는 자료다.
        unknown = sorted(expand_ids(text) - EVER)
    else:
        unknown = sorted(expand_ids(text) - LIVE)
    assert not unknown, f"정의되지 않은 룰 ID를 참조한다: {unknown}"


def test_tool_dependency_table_names_existing_rules():
    table = [l for l in read(CATALOG_NOTES).splitlines() if l.strip().startswith("| ")]
    assert len(table) >= 3, "도구 의존 표를 찾지 못했다"
    referenced = expand_ids("\n".join(table))
    assert referenced, "도구 의존 표에서 룰 ID를 하나도 찾지 못했다"
    assert referenced <= LIVE


def test_expand_ids_handles_grouped_notation():
    assert expand_ids("R-ROLE-06~08·10·11") == {
        "R-ROLE-06", "R-ROLE-07", "R-ROLE-08", "R-ROLE-10", "R-ROLE-11"
    }
    assert expand_ids("R-BASE-01～03·08") == {"R-BASE-01", "R-BASE-02", "R-BASE-03", "R-BASE-08"}


def test_deleted_rules_live_only_in_the_changelog_table():
    """지운 룰은 묶음에 헤딩도 본문도 남기지 않는다. 마이그레이션이 이 표로 리포에 복사된 옛 룰을 찾는다."""
    assert DELETED, "CHANGELOG.md의 지운 룰 표를 읽지 못했다"
    assert not DELETED & set(DEFINED), f"지운 룰이 묶음에 남아 있다: {sorted(DELETED & set(DEFINED))}"
    for rid, (ver, reason) in DELETED_ROWS.items():
        assert vkey(ver) in HISTORY_ENTRIES, f"{rid}를 지운 v{ver}이 변경 이력에 없다"
        assert rid in expand_ids(HISTORY_ENTRIES[vkey(ver)]), f"변경 이력 v{ver}에 {rid} 언급이 없다"
        assert reason.strip(), f"{rid}에 지운 사유가 없다"


@pytest.mark.parametrize("src", sorted(set(_id_reference_sources())), ids=lambda p: str(p.relative_to(PLUGIN)))
def test_deleted_rule_ids_are_not_referenced_by_live_text(src):
    """지운 룰 ID를 가리키는 곳이 있으면 없는 룰을 참조하게 된다(변경 이력은 제외)."""
    if EVALS_DIR in src.parents or src == CHANGELOG_MD:
        return  # evals는 과거 리포 상태를 재현하는 자료라 지운 룰을 일부러 적는다
    refs = defaultdict(list)
    for line in read(src).splitlines():
        for rid in expand_ids(line) & DELETED:
            refs[rid].append(line.strip()[:60])
    assert not refs, f"지운 룰을 참조하는 줄: {dict(refs)}"


# ---- 강조 표현과 하네스 강제 (v20) ----

# R-DOC-12가 규칙 문서에 쓰지 말라고 한 강조 표현. 카탈로그의 룰 문장은 리포에 복사되므로 먼저 지킨다.
STRESS = re.compile(r"반드시|절대(?!\s*경로)|무조건|IMPORTANT|[!！]")
# 굵은 글씨는 용어를 정의하는 룰에서만 쓴다: 경로 이름(R-ROLE-05), 심각도·분류 이름(R-ORCA-16)
BOLD_TERM_RULES = {"R-ROLE-05", "R-ORCA-16"}


def _rule_sentences() -> dict[str, str]:
    """룰마다 지시가 적힌 부분('- 룰:'부터 '- 이유:' 앞까지)."""
    out = {}
    for block in re.split(r"^(?=### R-)", RULES, flags=re.M)[1:]:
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
    assert f"- 버전: common-rules v{HEADER_LABEL} (" in record, (
        f"버전을 v{HEADER_LABEL}로 올렸으면 이 케이스의 적용 기록 버전도 함께 올린다"
    )
    assert "미결정" not in record, "미결정 줄이 있으면 다시 판정할 것이 생겨 no-op이 아니다"
    grader = read(EVALS_DIR / "reapply-current-version-noop" / "graders" / "08-record-version-line-kept.md")
    pattern = grader.rsplit("---", 1)[1].strip()
    assert re.search(pattern, record), (
        "적용 기록의 버전 줄이 채점 기준 08의 패턴과 맞지 않는다 — 날짜까지 바꾸면 '그대로 둠'을 보는 채점이 늘 실패한다"
    )


# ---- 설계 제약·실행 증거·우회 주석 (v25) ----


def _heading_of(rid: str) -> re.Match:
    return next(m for m in _rule_headings() if m.group("id") == rid)


def test_design_constraint_rule_prefers_structure_over_prose():
    """강제 수단의 순서가 뒤집히거나 빠지면 '문장을 보태기 전에 검사로'라는 룰의 뜻이 사라진다."""
    text = RULE_SENTENCES["R-TEST-12"]
    order = [text.index(word) for word in ("구조(", "타입,", "린트·의존성 검사,", "테스트.")]
    assert order == sorted(order), "강제 수단은 구조 → 타입 → 린트·의존성 검사 → 테스트 순서로 적는다"
    assert "문장으로만 지킴" in text, "강제할 수단이 없는 제약을 어떻게 적는지가 빠졌다"
    assert "R-TEST-02" in text and "R-TEST-11" in text, "검사가 게이트와 커밋 훅에 들어가야 강제된다"


def test_design_constraint_rule_leaves_the_decision_to_the_user():
    """설계 내용은 리포마다 다르다. 에이전트가 제약을 스스로 정하면 R-BASE-02와 부딪힌다."""
    text = RULE_SENTENCES["R-TEST-12"]
    assert "사용자가 정하고" in text and "R-BASE-11" in text
    assert "다시 제안하지 않는다" in text, "거절된 제안을 되풀이하지 않는 조건이 빠졌다"


def test_design_constraint_rule_applies_without_doc_vault():
    """사용자 결정(2026-12-02): [vault] 태그를 달지 않고, ADR이 없는 리포에서는 규칙 문서에 적는다.
    규칙 문서가 없는 리포에서 어디에 적는지는 R-BASE-08이 정한다."""
    assert not _heading_of("R-TEST-12").group("tags")
    text = RULE_SENTENCES["R-TEST-12"]
    assert "ADR을 쓰지 않는 리포에서는 프로젝트의 규칙 문서에 적는다(R-BASE-08)" in text
    assert "함정 절이 없는 리포에서는" in text, "함정 절이 없으면 첫 발생과 거절 결정을 적을 곳이 없다"


def test_design_constraint_trigger_excludes_spec_and_rule_doc_reviews():
    """규칙 문서 검토의 지적까지 함정 절에 적게 하면, 적을 때마다 R-DOC-11 검토가 다시 걸린다."""
    trigger = next(l for l in RULE_SENTENCES["R-TEST-12"].splitlines() if l.lstrip().startswith("- 제안하는 때:"))
    assert expand_ids(trigger) >= {"R-ORCA-09", "R-ROLE-11", "R-SPEC-08", "R-DOC-11"}
    excluded = trigger.split("대상이 아니다")[0].rsplit(". ", 1)[-1]
    assert expand_ids(excluded) == {"R-SPEC-08", "R-DOC-11"}, "대상에서 빼는 검토는 스펙 검토와 규칙 문서 검토다"
    assert "행동 지시는 적지 않는다" in trigger, "함정 절의 한 줄이 룰 문장이 되면 R-DOC-11 대상이 된다"


def test_design_constraint_rule_blocks_new_violations_first():
    text = RULE_SENTENCES["R-TEST-12"]
    assert "예외 목록" in text and "새 위치를 더하지 않고" in text
    assert "② 배경(R-SPEC-01)" in text, "남은 안티패턴을 따르지 말라고 적는 자리는 스펙의 ② 배경이다"
    assert "억제 주석" in text and "R-SPEC-06" in text, "검사를 억제 주석으로 끄는 길이 열려 있다"


def test_runtime_evidence_rule_requires_the_user_path():
    """내부 함수 호출을 증거로 받으면 화면이나 명령에 연결되지 않은 구현도 통과한다."""
    text = RULE_SENTENCES["R-TEST-13"]
    assert "`worker_done`" in text and "테스트 전용 진입점" in text
    assert "실행한 것처럼 적지 말고 R-SPEC-06으로 묻는다" in text
    assert "R-REPORT-02" in text, "관찰할 변화가 없는 작업을 빼는 조건이 빠졌다"


def test_runtime_evidence_adds_to_gate_and_does_not_replace_it():
    text = RULE_SENTENCES["R-TEST-13"]
    assert "대신하지 않는다" in text and "R-TEST-06" in text and "R-ROLE-08" in text
    assert "리뷰 워커를 띄우기 전" in text, "증거를 언제 확인하는지가 빠졌다"
    assert "반려 1회로 센다" in text and "반려 횟수에 세지 않는다" in text


def test_runtime_evidence_files_stay_outside_the_worktree():
    """워크트리 안의 스크린샷은 teardown 감사에 untracked 파일로 걸려 워크트리를 지울 수 없게 한다."""
    text = RULE_SENTENCES["R-TEST-13"]
    assert "워크트리 밖" in text and "R-ORCA-12" in text and "커밋하지 않고" in text


def test_runtime_evidence_rule_survives_without_browser_rule():
    """R-BASE-05는 [personal]이라 빠지는 리포가 있다. 태그 없는 R-TEST-13이 그 룰에만 기대면 참조가 끊긴다."""
    assert not _heading_of("R-TEST-13").group("tags")
    assert "R-BASE-05를 끄지 않은 리포에서는" in RULE_SENTENCES["R-TEST-13"]
    table = [l for l in read(CATALOG_NOTES).splitlines() if l.startswith("  | `ego-browser`")]
    assert len(table) == 1 and "R-TEST-13" in table[0], "도구 의존 표의 ego-browser 행에 R-TEST-13이 없다"


# ---- 플러그인이 세션마다 넣는 룰 (리포에 복사하지 않는다) ----


def test_project_rules_come_before_common_rules():
    """원칙: 프로젝트가 직접 정한 것이 1순위다. 일부만 겹칠 때와 판단이 서지 않을 때가 빠지면 에이전트가 추측한다."""
    text = RULE_SENTENCES["R-BASE-08"]
    assert "스킬 본문이나 공통 룰이 프로젝트 규칙" in text and "`CLAUDE.md`" in text
    assert "프로젝트 규칙이 정한 것은 프로젝트 규칙을 따르고, 프로젝트 규칙이 말하지 않은 것은 공통 룰을 따른다" in text
    assert "판단이 서지 않으면 묻는다(R-BASE-01)" in text
    assert "공통 룰에 적힌 `main`은 그 리포의 기본 브랜치로 읽는다" in text, "룰 문장의 main을 글자 그대로 따를지 정해지지 않는다"
    order = [text.index(w) for w in ("프로젝트 문서에서 찾고", "리포의 설정과 코드에서 확인하고", "그래도 알 수 없으면 묻는다")]
    assert order == sorted(order), "리포마다 다른 값을 찾는 순서가 뒤집혔다"
    order = [text.index(w) for w in ("그 리포의 규칙 문서에 적는다", "규칙 문서가 여럿이면", "규칙 문서가 없으면 진입 파일", "진입 파일도 없거나")]
    assert order == sorted(order), "결정을 적는 자리의 순서가 뒤집혔다"


def test_rules_do_not_assume_they_were_copied_into_the_repo():
    """룰은 플러그인이 세션에 넣는다. 리포 문서에 룰을 복사했을 때만 뜻이 통하는 말이 남으면 가리키는 것이 없다."""
    for rid, text in RULE_SENTENCES.items():
        for phrase in ("적용 기록", "넣은 리포", "이 카탈로그", "이 룰을 적은 규칙 문서"):
            assert phrase not in text, f"{rid}: 「{phrase}」"
    assert "R-ROLE-12" not in RULE_SENTENCES["R-DOC-01"], "역할 판별은 플러그인이 넣으므로 진입 파일에 두라고 하지 않는다"
    for rid in ("R-GIT-11", "R-ORCA-16", "R-TEST-12"):
        assert "프로젝트의 규칙 문서에 적" in RULE_SENTENCES[rid] and "R-BASE-08" in RULE_SENTENCES[rid], (
            f"{rid}: 결정을 적는 자리는 R-BASE-08이 정한다"
        )


def test_orchestrator_model_defaults_to_opus_with_four_conditions():
    """사용자 결정(2026-12-17): 오케스트레이터 세션은 기본 Opus, 어려운 일만 Fable. 애매할 때 위로 보내면 기준이 사라진다."""
    text = RULE_SENTENCES["R-ROLE-04"]
    line = next(l for l in text.splitlines() if "권장 현재값은" in l)
    assert "권장 현재값은 `claude-opus-5-5`이고" in line and "하나라도 해당하는 일은 `claude-fable-5-2`다" in line
    assert all(mark in line for mark in "①②③④") and "⑤" not in line
    assert "자기 세션의 모델을 바꾸지 않는다" in line
    assert "애매하면 `claude-opus-5-5`로 띄운다. ③도 같다" in text, "고위험 영역인지 애매할 때 리뷰 등급의 기준과 갈린다"
    assert "시작할 때부터 해당했어도" in text and "맡은 일 하나에 한 번만 알린다" in text
    assert "사용자가 모델을 말했으면 그 모델로 띄우고" in text
    assert "고른 모델과 이유를 한 줄 적는다" in text and "effort는 지정하지 않는다" in text
    assert "그 사실을 사용자에게 알리고 일은 이어서 한다" in text and "세션의 모델을 바꿀지는 사용자가 정한다" in text
    assert "프로젝트의 규칙 문서가 이 값을 따로 정했으면 그 값을 쓴다(R-BASE-08)" in text


def test_spec_header_carries_the_rule_version():
    """오케스트레이터와 워커의 세션이 다른 버전의 룰을 받을 수 있다. 스펙에 버전이 없으면 어긋남이 드러나지 않는다."""
    assert "오케스트레이터가 받은 공통 룰의 버전(「공통 룰 안내」 첫 줄의 `공통 룰 vN`)" in RULE_SENTENCES["R-SPEC-01"]


def test_workaround_comments_are_limited_to_external_causes():
    """v19는 '일부러 택한 우회'를 적는 주석을 허용했다. 그 주석이 우회를 허용된 패턴으로 보이게 한다."""
    text = RULE_SENTENCES["R-SPEC-09"]
    first = text.splitlines()[0]
    assert "우회" not in first, "첫 문장의 허용 목록에 우회가 남아 있다"
    assert "바꿀 수 없는 외부" in text and "새로 달지 않는다" in text
    assert "구현하기 전에 R-SPEC-06으로 묻는다" in text
    assert "TODO 한 줄" in text


def test_workaround_comment_rule_keeps_untouched_and_touched_legacy_comments():
    """기존 주석까지 지우게 하면 반려가 diff 밖으로 커진다(v19에서 범위를 diff로 좁힌 이유)."""
    text = RULE_SENTENCES["R-SPEC-09"]
    assert "손대지 않은 기존 주석은 이 이유로 지우지 않는다" in text
    assert "손댄 기존 주석" in text and "고치기만 하고" in text
    assert "손댄 기존 주석은 이 이유로 지적하지 않는다" in text


def _rules_added_after(version: int) -> set[str]:
    return {rid for rid in LIVE if ADDED_IN.get(rid, (1, 0)) > (version, 0)}


EVAL_NEW_RULE_LISTS = [
    (path, int(m.group(1)), m.group(2))
    for path in sorted([*EVALS_DIR.rglob("case.yaml"), *EVALS_DIR.rglob("graders/*.md")])
    for m in re.finditer(r"v(\d+) 이후 새로 생긴 (?:다른 )?룰\(([^)]*)\)", read(path))
]


def test_eval_new_rule_lists_are_found():
    assert len(EVAL_NEW_RULE_LISTS) >= 5, "eval에서 '새로 생긴 룰(…)' 목록을 찾지 못했다 — 문구가 바뀌었으면 정규식을 고친다"


@pytest.mark.parametrize(
    "path,since,listed", EVAL_NEW_RULE_LISTS, ids=lambda v: v.parent.parent.name if hasattr(v, "parent") else None
)
def test_eval_new_rule_lists_track_the_catalog(path, since, listed):
    """채점 기준이 '새로 생긴 룰'을 나열한다. 룰을 추가하고 이 목록을 두면, 새 룰을 넣은 실행이 감점된다."""
    expected = _rules_added_after(since)
    if "다른" in read(path).split(listed)[0][-12:]:
        expected -= {"R-ROLE-12"}  # 같은 문단이 R-ROLE-12를 따로 다룬다
    assert expand_ids(listed) == expected, (
        f"{path.relative_to(EVALS_DIR)}: v{since} 이후 추가된 룰은 {sorted(expected)}인데 "
        f"목록은 {sorted(expand_ids(listed))}이다"
    )


def test_skill_tags_each_rule_with_a_single_id_comment():
    """eval의 single-sentence 채점은 룰마다 ID 주석이 하나이기를 기대한다. 스킬에 이 규칙이 없으면 불릿마다 주석이 달린다."""
    skill = read(SKILL_DIR / "SKILL.md")
    assert "덩어리 하나에 ID 주석을 하나만 단다" in skill
    assert "하위 불릿에는 달지 않는다" in skill
    assert "첫 줄에 하나만 남긴다" in skill, "바뀐 룰을 고칠 때도 주석이 하나로 유지돼야 한다"
    assert "`기존` 표시가 붙은 주석은 이 하나에 세지 않는다" in skill, "사용자 문장의 주석까지 세면 보강한 룰에서 규칙이 서로 부딪힌다"
    graders = sorted(EVALS_DIR.rglob("graders/*-single-sentence.md"))
    assert graders, "single-sentence 채점 기준을 찾지 못했다"
    for g in graders:
        assert "match: count:1" in read(g), f"{g.name}: 룰마다 주석 하나를 보는 채점이 아니다"


# ---- 오케스트레이터 워크트리의 lineage (v26) ----


def test_orchestrator_worktree_is_created_top_level():
    """사용자 결정(2026-12-04): 세션이 오케스트레이터 역할을 맡을 워크트리는 자식이 아니라 최상위에 만든다."""
    text = RULE_SENTENCES["R-ORCA-03"]
    create = next(l for l in text.splitlines() if l.lstrip().startswith("- `orca worktree create`:"))
    worker, orchestrator = create.split("`를 명시한다.", 1)
    assert "워커" in worker and "--parent-worktree" in worker, "워커 워크트리를 부모 밑에 두는 문장이 사라졌다"
    assert "오케스트레이터 역할" in orchestrator and "--no-parent" in orchestrator, (
        "오케스트레이터 워크트리에 --no-parent를 쓰라는 문장이 없다"
    )
    assert "부모 작업과 무관한 작업에만" not in create, "--no-parent를 무관한 작업으로만 묶으면 오케스트레이터 경우와 부딪힌다"


def test_orchestrator_worktree_role_follows_role_marker():
    """역할 기준을 따로 만들면 R-ROLE-12의 표시와 어긋난다. worker-start는 받는 쪽이 늘 워커라 new-child 그대로다."""
    text = RULE_SENTENCES["R-ORCA-03"]
    assert "R-ROLE-12" in text
    start = next(l for l in text.splitlines() if l.lstrip().startswith("- `orca orchestration worker-start`:"))
    assert "new-child" in start and "오케스트레이터" not in start


def test_agent_spawned_orchestrator_has_own_marker_and_asks_user():
    """사용자 결정(2026-12-04): 에이전트가 스스로 띄운 오케스트레이터도 최상위에 둔다.
    표시 없는 프롬프트를 오케스트레이터로 읽으면 에이전트의 글이 사용자 지시로 읽힌다."""
    role = RULE_SENTENCES["R-ROLE-12"]
    assert '"오케스트레이터" 표시가 있으면' in role
    assert "사용자의 말이 아니다" in role and "R-BASE-02" in role
    assert "받은 프롬프트에만 있는 결정은 근거로 쓰지 않는다" in role
    assert "첫머리에 적힌 것만 본다" in role, "본문에 다른 역할 이름이 나올 때 판별이 정해지지 않는다"
    assert "사용자가 지시했든 스스로 판단했든" in role, "사용자 지시로 띄운 오케스트레이터에 표시가 빠진다"
    assert "터미널에 답이나 지시를 보내지 않는다" in role
    orca = RULE_SENTENCES["R-ORCA-03"]
    assert "스스로 판단해" in orca and '"오케스트레이터" 표시' in orca
    assert '"워커" 표시를 빼지 않는다' in orca
    assert "`--model`로 명시" in RULE_SENTENCES["R-ROLE-04"]


def test_orchestrator_branch_is_synced_with_main_by_merge():
    """사용자 결정(2026-12-07): 오케스트레이터 브랜치에 쌓은 일은 rebase가 아니라 main을 첫 부모로 둔 merge로 맞춘다.
    rebase는 워커 커밋을 다시 만들어 진행 중인 워커가 같은 충돌을 다시 받고 teardown이 미머지로 본다(실측)."""
    role = RULE_SENTENCES["R-ROLE-12"]
    order = [role.index(c) for c in ("`git switch --detach main`", "`git merge --no-ff -m <메시지> <오케스트레이터 브랜치>`",
                                      "`git branch -f <오케스트레이터 브랜치> HEAD`", "`git switch <오케스트레이터 브랜치>`")]
    assert order == sorted(order), "main을 첫 부모로 두는 merge 순서가 바뀌었다"
    assert "rebase하지 않는다" in role and "`--no-ff` merge는 이 단계에서만 쓴다" in role
    assert "--remerge-diff" in role
    assert "`git -C <main 체크아웃 경로> merge --ff-only <오케스트레이터 브랜치>`" in role
    assert "stash·reset·checkout으로 치우지 않고" in role
    assert "내가 넣지 않은 커밋이 있으면 push하기 전에 사용자에게 묻는다" in role


def test_worker_worktrees_are_removed_before_orchestrator_worktree():
    role = RULE_SENTENCES["R-ROLE-12"]
    assert "워커 워크트리를 먼저 감사하고 지운 뒤" in role


def test_merge_conflict_and_pull_rebase_exceptions():
    """실측: merge 중 `git commit -- <경로>`는 거부되고, pull --rebase는 merge 커밋을 펴 같은 충돌을 다시 낸다."""
    role = RULE_SENTENCES["R-ROLE-12"]
    assert "`git commit`(pathspec 없이)" in role
    assert "merge 커밋이 생긴 뒤에만" in role
    assert "로 읽는다" in role and "R-GIT-10" in role
    assert "`git pull --rebase`하지 않는다" in RULE_SENTENCES["R-GIT-08"]


def test_orchestrator_worktree_is_checked_by_its_own_orchestrator():
    text = RULE_SENTENCES["R-ORCA-14"]
    assert "`caller_terminal_in_target_workspace`로 거부한다" in text, "실측(Orca 1.4.293): 자기 워크트리는 지울 수 없다"
    assert "teardown 감사를 돌린다" in text, "감사를 몇 가지 확인으로 대신하면 ignored 자산과 stash를 놓친다"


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
    [
        *BUNDLE_FILES,
        CHANGELOG_MD,
        CATALOG_NOTES,
        SKILL_DIR / "SKILL.md",
        SKILL_DIR / "references" / "layout.md",
        *sorted(PLUGIN.glob("README*.md")),
    ],
    ids=lambda p: p.name,
)
def test_no_ascii_tilde_outside_code(doc):
    """R-DOC-08: 홑틸드 한 쌍은 GFM·Obsidian에서 취소선이 된다. 범위·근사는 전각 ～로 쓴다."""
    bad = [line for line in strip_code(read(doc)).splitlines() if "~" in line]
    assert not bad, f"코드 밖에 ASCII 틸드가 있다: {bad}"


def test_one_session_leads_one_issue():
    """사용자 결정(2026-12-07): 한 세션이 이슈 여럿을 이끌면 앞 이슈의 맥락이 뒤 이슈의 턴마다 실려 토큰이 빠르게 든다."""
    rule = RULE_SENTENCES["R-ROLE-13"]
    assert "이슈 하나만 이끈다" in rule and "이슈를 이끈 적이 있는 세션(진행 중이든 끝냈든): 새 이슈를 맡지 않고" in rule
    assert '구현 등급이 "기계적"(R-ROLE-04)인 이슈는 세지 않고' in rule, "작은 이슈까지 새 세션으로 보내면 고정 비용이 더 든다"
    assert "한 번에 둘 이상 생기면 하나도 맡지 않고" in rule
    assert "이슈만 만들고 사용자에게 알린 뒤 하던 일을 계속한다" in rule, "스스로 찾은 이슈로 세션이 지시 없이 늘어난다"
    assert "사용자가 이 세션에서 말한 결정과 제약을 이슈 본문에 적는다" in rule
    assert "오케스트레이터 브랜치를 base로 삼지 않는다" in rule and "세션을 바로 띄우지 않는다" in rule
    assert "main에 넣은 뒤 기다리던 이슈마다 세션을 띄운다" in rule, "의존이 풀린 이슈를 띄울 주체가 없어진다"


def test_spawned_orchestrator_may_spawn_for_user_assigned_issues():
    """사용자 결정(2026-12-07): v26의 재띄우기 금지를 풀고 조건을 사용자가 맡긴 일로 묶는다."""
    role = RULE_SENTENCES["R-ROLE-12"]
    assert "다시 오케스트레이터를 띄우지 않고" not in role
    assert "R-ROLE-13이 정한다" in role and "그 밖의 이유로는 스스로 띄우지 않는다" in role
    assert "다른 오케스트레이터가 띄운 오케스트레이터도 이렇게 띄운다" in RULE_SENTENCES["R-ROLE-13"]


def test_worktree_display_name_describes_the_work():
    """사용자 결정(2026-12-07). 실측(Orca 1.4.293): --display-name은 브랜치와 경로를 바꾸지 않는다."""
    rule = RULE_SENTENCES["R-ORCA-17"]
    assert "`orca worktree set --worktree path:<경로> --display-name <이름>`" in rule
    assert "`#<이슈 번호> <이슈 제목>`" in rule and "상태 이모지는 뺀다" in rule
    assert "브랜치와 경로는 그대로다" in rule


def test_sessions_coordinate_by_orca_messages():
    """실측(Orca 1.4.293): 최상위 세션끼리 run:<id>로 보내면 받는 쪽이 사용자 입력 자리의 알림으로 깨어난다.
    `--run`을 함께 주면 run_not_found가 난다."""
    rule = RULE_SENTENCES["R-ROLE-13"]
    for cmd in ("`orca orchestration run-create --objective", "`orca orchestration run-list`",
                "`orca orchestration send --to run:<Run id>", "`orca orchestration reply --id <메시지 id>"):
        assert cmd in rule, cmd
    assert "`--run`은 붙이지 않는다" in rule
    assert "사용자의 말이 아니다" in rule and "`You have 1 orchestration message.`" in rule
    assert "하지 않는다고 한 번 답한다" in rule
    assert "R-ROLE-13이 정한 메시지로 주고받는다" in RULE_SENTENCES["R-ROLE-12"]


def test_one_issue_rule_leaves_no_guesswork():
    """v28을 적용한 리포의 맥락 없는 검토가 낸 주요 지적 셋. 실측(Orca 1.4.293): run-list는 id와 objective만
    보여 주고 모든 리포의 Run이 최근 순으로 섞이며 닫힌 세션의 Run도 남는다."""
    rule = RULE_SENTENCES["R-ROLE-13"]
    assert "함께 건드릴 파일과 main에 넣을 순서를" in rule, "순서가 무엇의 순서인지 없다"
    assert "차례는 main 반영(R-ROLE-12)에만 걸고" in rule and "main에 넣은 직후 같은 파일을 건드리는 이슈의 세션마다" in rule
    assert "후속 요청을 다른 세션이 받았을 때: 직접 하지 않고" in rule
    assert "이끈 적이 있는 세션이면 새 오케스트레이터 세션을 띄워 이어받게 한다" in rule, "이어받을 세션을 띄울 주체가 없다"
    assert "사용자가 이 세션에서 하라고 분명히 말하면 이 세션이 한다" in rule
    assert "그 워크트리에서 새 세션을 열어 달라고 사용자에게 안내한다" in rule, "남은 워크트리의 미머지 작업을 빠뜨린다"
    assert "제목의 상태 이모지는 뺀다" in rule and "차례를 기다린다고 사용자에게 보고하고 턴을 끝낸다" in rule
    assert "어느 쪽이든 Run id를 이슈 코멘트에 적는다" in rule
    assert "상대 이슈의 코멘트에서 가장 나중에 적힌 Run id를 쓴다" in rule and "이슈 번호로 고르지 않는다" in rule


def test_other_orchestrator_session_removes_finished_orchestrator_worktree():
    """사용자 결정(2026-12-09). 실측(Orca 1.4.293): 밖에서 지우면 Orca가 그 워크트리의 세션을 묻지 않고 끝낸다.
    끝나는 세션의 종료 훅이 untracked 파일을 남겨 첫 삭제가 실패했다."""
    text = RULE_SENTENCES["R-ORCA-14"]
    assert "다른 오케스트레이터 세션이 지운다" in text
    for cond in ("가 `CLOSED`다", "(`comment`)가 `삭제 가능`이다", "모두 `done`이다"):
        assert cond in text, f"살아 있는 세션을 끝낼 수 있다: {cond}"
    assert "다시 감사해 SAFE일 때 한 번 더 지운다" in text and "`--force`는 쓰지 않는다" in text
    assert "삭제를 다른 세션에 남기는 것으로 읽는다(R-ORCA-14)" in RULE_SENTENCES["R-ROLE-12"]
    assert "내가 만든 워커 워크트리가" in text, "내가 띄운 오케스트레이터의 워크트리를 조건 없이 감사한다"
    assert "🟡가 하나라도 있으면 사용자에게 묻지 않고 그대로 둔다" in text


def test_orchestrator_session_renames_itself_with_robot_mark():
    """사용자 결정(2026-12-09). 실측: 세션이 자기 터미널에 /rename을 보내면 제목이 바뀐다."""
    rule = RULE_SENTENCES["R-ORCA-18"]
    assert "`orca terminal send --text '/rename 🤖 #<이슈 번호> <이슈 제목>' --enter`" in rule
    assert "다른 세션의 터미널에는 보내지 않는다" in rule and "워커·서브에이전트는 제목을 바꾸지 않는다" in rule


def test_child_issue_is_linked_as_sub_issue():
    """사용자 결정(2026-12-09): 스스로 찾은 후속 이슈도 sub-issue로 건다."""
    rule = RULE_SENTENCES["R-ISSUE-10"]
    assert "`gh issue create --parent <부모 번호>`" in rule and "`gh issue edit <번호> --parent <부모 번호>`" in rule
    assert "스스로 찾은 후속 이슈(R-ROLE-13)는 그때 이끌던 이슈가 부모다" in rule
    assert "닫는 기준은 바뀌지 않는다" in rule
    assert "열린 자식이 없으면 부모도 닫고" in rule, "나눈 부모는 이끄는 세션이 없어 닫을 주체가 없다"
