"""worktree-teardown: 스킬 설명과 감사 규칙 표의 항목 수가 일치하는지 검사.

감사 항목 수는 SKILL.md description(트리거·요약)과 audit-rules.md 표, 표 위 요약 문장
세 곳에 있다. 항목을 추가할 때(audit-rules.md §8) 한 곳만 고치면 스킬이 항목을 빠뜨린다.
"""

from __future__ import annotations

import re

from conftest import PLUGINS_DIR, read, split_frontmatter

SKILL_DIR = PLUGINS_DIR / "worktree-teardown" / "skills" / "worktree-teardown"
AUDIT = read(SKILL_DIR / "references" / "audit-rules.md")
SECTION3 = AUDIT.split("## 3. Audit items", 1)[1].split("\n### ", 1)[0]
ROWS = [
    [c.strip() for c in line.strip().strip("|").split("|")]
    for line in SECTION3.splitlines()
    if re.match(r"^\|\s*\d+\s*\|", line)
]


def test_audit_items_are_numbered_sequentially():
    assert [int(r[0]) for r in ROWS] == list(range(1, len(ROWS) + 1))


def test_skill_description_count_matches_table():
    meta, _ = split_frontmatter(read(SKILL_DIR / "SKILL.md"))
    m = re.search(r"Runs (\d+) audit items", meta["description"])
    assert m, "description에서 감사 항목 수를 찾지 못했다"
    assert int(m.group(1)) == len(ROWS)


def test_mechanical_plus_judgment_matches_table():
    m = re.search(r"(\d+) mechanical items .*? and (\d+) judgment item", SECTION3)
    assert m, "§3 요약 문장을 찾지 못했다"
    mechanical, judgment = int(m.group(1)), int(m.group(2))
    assert mechanical + judgment == len(ROWS)
    # 판단 항목은 자동으로 BLOCKED를 주지 않는다 → 표의 BLOCKED 칸이 never
    never = [r for r in ROWS if r[-1].lower() == "never"]
    assert len(never) == judgment


def test_section_references_in_table_exist():
    sections = set(re.findall(r"^### (3\.\d+) ", AUDIT, re.M))
    cited = set(re.findall(r"§(3\.\d+)", "\n".join("|".join(r) for r in ROWS)))
    assert cited <= sections, f"표가 없는 절을 가리킨다: {cited - sections}"


def test_agent_deletion_exception_is_wired():
    """에이전트 삭제 예외: 설정 섹션·종료 상태·안전 계약이 서로를 가리켜야 한다."""
    config = read(SKILL_DIR / "references" / "project-config.md")
    skill = read(SKILL_DIR / "SKILL.md")
    assert "`## Agent deletion`" in config
    assert "### 7.1 Agent-deletion exception" in AUDIT
    assert "| `DELETED` |" in AUDIT
    assert "§7.1" in AUDIT.split("## 7. Safety contract", 1)[1].split("\n", 3)[2]
    assert "§7.1" in skill and "`DELETED`" in skill


def test_temp_leftovers_check_is_wired():
    """임시파일 점검: 규칙·설정·스크립트의 이름이 어긋나면 점검이 조용히 빠진다."""
    section = AUDIT.split("### 3.8 ", 1)[1].split("\n## ", 1)[0]
    script = read(SKILL_DIR / "scripts" / "temp_leftovers.py")
    config = read(SKILL_DIR / "references" / "project-config.md")
    assert "scripts/temp_leftovers.py" in section
    assert "scripts/temp_leftovers.py" in read(SKILL_DIR / "SKILL.md")
    assert "`## Temp locations`" in section and "`## Temp locations`" in config
    for word in ("OWNED", "SHARED", "BUSY", "NAME", "HARNESS", "UNVERIFIED", "linked:", "main:", "other:", "--root", "--ignore"):
        assert word in section and word.rstrip(":") in script, word
