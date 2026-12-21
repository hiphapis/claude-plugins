#!/usr/bin/env python3
"""공통 룰을 세션에 넣는 훅.

사용: session_start.py always | index | subagent | status [폴더] [--config 경로]

- always   SessionStart. 상시 룰 전문을 낸다.
- index    SessionStart. 헤더, 묶음을 여는 때, 묶음별 룰 목록을 낸다.
- subagent SubagentStart. 서브에이전트용 짧은 문자열을 낸다.
- status   훅이 아니다. `/common-rules` 스킬이 상태 보기와 설정에 쓴다. 폴더(없으면 세션을 연 폴더)를
           훅과 같은 코드로 판정해 JSON으로 낸다. 꺼 둔 리포와 옛 방식 리포에서도 키와 태그를 낸다.
           --config는 설정 파일 대신 읽을 후보 파일이다. 스킬이 실제 파일을 바꾸기 전에 후보를 검증한다.
           HOME을 바꿔 검증하면 git이 ~/.gitconfig를 읽지 않아 리포 키가 달라질 수 있다.

표준 라이브러리만 쓰고 Python 3.9 문법으로 쓴다. 훅은 어느 `python3`로 돌지 모르고,
문법 오류는 "불러오지 못했다"는 안내도 내지 못한 채 조용히 죽기 때문이다.
설계: docs/plans/2026-12-11-common-rules-auto-load.md
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# 훅이 받은 경로 꼴을 그대로 쓴다. 심볼릭 링크를 풀지 않는다.
PLUGIN_ROOT = Path(os.path.abspath(__file__)).parent.parent
RULES_DIR = PLUGIN_ROOT / "rules"
ALWAYS_FILE = "00-always.md"
CONFIG_RELPATH = Path(".claude") / "common-rules.json"

EVENTS = {"always": "SessionStart", "index": "SessionStart", "subagent": "SubagentStart"}
ALWAYS_TITLE = "공통 룰 상시 룰"
INDEX_TITLE = "공통 룰 안내"

# 전제 태그는 셋으로 나뉜다. 여기 없는 태그가 룰 제목에 있으면 예외를 낸다.
# 모르는 태그를 지나치면 새 태그의 룰이 조용히 들어가거나 빠진다.
JUDGED_TAGS = ("gh", "vault")  # 훅이 리포를 보고 판정한다
ALWAYS_ON_TAGS = ("ko", "personal")  # 판정하지 않고 늘 켠다
MARK_TAGS = ("outward",)  # 전제가 아니라 표시다
KNOWN_TAGS = set(JUDGED_TAGS + ALWAYS_ON_TAGS + MARK_TAGS)

HEADING = re.compile(r"^### (R-[A-Z]+-\d{2}) (.+?) (★{1,5})((?: \[[a-z]+\])*)$")
RULE_ID = re.compile(r"R-([A-Z]+)-(\d{2})")
# 묶음 파일 끝에 둘 수 있는 절. 그 시점에 함께 봐야 하는데 다른 묶음에 있는 룰을 가리킨다.
# 룰이 아니므로 마지막 룰의 본문에 붙지 않게 떼어 낸다. 에이전트는 묶음 파일을 읽을 때 이 절을 본다.
RELATED_HEADING = "## 다른 묶음의 관련 룰"
LOG_FILE = "common-rules-log.md"
LOG_SECTION = re.compile(r"^## 공통 룰 적용 기록", re.M)
ENTRY_FILES = ("AGENTS.md", "CLAUDE.md")

# 훅 전체의 제한은 10초다(hooks.json). git 호출을 모두 합쳐 이 시간을 넘기면 멈추고 안내를 낸다.
# 제한에 걸려 죽은 훅은 아무것도 내지 못한다.
GIT_BUDGET_SECONDS = 7.0
_STARTED = time.monotonic()

# R-ROLE-12의 서브에이전트 문장에서 주어("서브에이전트는")와 참조 ID를 뺀 것. 테스트가 두 곳을 견준다.
SUBAGENT_ROLE = (
    "받은 지시만 하고, 오케스트레이터나 워커가 주어인 룰을 자기 일로 읽지 않는다. "
    "코드를 쓰지 않는다. 코드 편집을 지시받았으면 하지 말고 그 사실을 결과에 적어 돌려준다."
)
SUBAGENT_KOREAN = "출력은 한글로 쓴다."


class ConfigError(Exception):
    """설정 파일이 깨졌거나 형식이 틀렸다. 룰을 넣지 않고 무엇이 틀렸는지 알린다."""


# ---- 카탈로그 ----


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_bundle(path: Path) -> dict:
    text = read_text(path)
    if not text.startswith("---\n"):
        raise ValueError(f"{path.name}이 머리(---)로 시작하지 않는다")
    head, sep, body = text[4:].partition("\n---\n")
    if not sep:
        raise ValueError(f"{path.name}의 머리가 닫히지 않았다")
    meta = {}
    for line in head.splitlines():
        key, colon, value = line.partition(": ")
        if not colon:
            raise ValueError(f"{path.name}의 머리에 `키: 값` 꼴이 아닌 줄이 있다: {line}")
        meta[key] = value.strip()
    body, _, related = body.partition("\n" + RELATED_HEADING + "\n")
    rules = []
    for block in re.split(r"^(?=### )", body, flags=re.M):
        if not block.strip():
            continue
        first = block.split("\n", 1)[0]
        m = HEADING.match(first)
        if not m:
            raise ValueError(f"{path.name}에서 룰 제목을 읽지 못했다: {first}")
        tags = re.findall(r"\[([a-z]+)\]", m.group(4))
        unknown = [t for t in tags if t not in KNOWN_TAGS]
        if unknown:
            raise ValueError(f"{m.group(1)}에 모르는 태그가 있다: {unknown}")
        rules.append({"id": m.group(1), "title": m.group(2), "tags": tags, "text": block.strip()})
    if not rules:
        raise ValueError(f"{path.name}에 룰이 없다")
    return {"file": path.name, "meta": meta, "rules": rules, "related": related.strip()}


def load_catalog() -> dict:
    files = sorted(RULES_DIR.glob("*.md"))
    bundles = [load_bundle(p) for p in files]
    by_file = {b["file"]: b for b in bundles}
    if ALWAYS_FILE not in by_file:
        raise ValueError(f"{ALWAYS_FILE}이 없다: {RULES_DIR}")
    always = by_file[ALWAYS_FILE]
    version = always["meta"].get("version")
    if not version:
        raise ValueError(f"{ALWAYS_FILE}의 머리에 version이 없다")
    on_demand = [b for b in bundles if b["file"] != ALWAYS_FILE]
    for b in on_demand:
        if not b["meta"].get("bundle") or not b["meta"].get("when"):
            raise ValueError(f"{b['file']}의 머리에 bundle이나 when이 없다")
    if always["related"]:
        # 상시 룰은 훅이 룰 단위로 골라 내므로 룰 밖의 글이 세션에 닿지 않는다
        raise ValueError(f"{ALWAYS_FILE}에는 「{RELATED_HEADING[3:]}」 절을 둘 수 없다")
    ids = [r["id"] for b in bundles for r in b["rules"]]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise ValueError(f"룰 ID가 두 번 나온다: {dupes}")
    plugin = json.loads(read_text(PLUGIN_ROOT / ".claude-plugin" / "plugin.json"))
    return {
        "version": version,
        "plugin_version": plugin["version"],
        "always": always,
        "bundles": on_demand,
        "rules": {r["id"]: r for b in bundles for r in b["rules"]},
        "order": ids,
        "deleted": deleted_rule_ids(),
    }


def deleted_rule_ids() -> set:
    """CHANGELOG.md의 지운 룰 표에 있는 ID. 설정의 `skip`에 남아 있어도 틀린 것으로 보지 않는다."""
    path = PLUGIN_ROOT / "CHANGELOG.md"
    if not path.is_file():
        return set()
    section = read_text(path).partition("## 지운 룰")[2].partition("\n## ")[0]
    return set(re.findall(r"^\| (R-[A-Z]+-\d{2}) \|", section, re.M))


def fmt_ids(ids, order) -> str:
    """R-ISSUE-01～05·07, R-ORCA-12 꼴로 줄여 적는다. 셋 이상 이어지면 범위로 묶는다."""
    by_cat = {}
    for rid in sorted(set(ids), key=order.index):
        cat, num = RULE_ID.fullmatch(rid).groups()
        by_cat.setdefault(cat, []).append(int(num))
    parts = []
    for cat, nums in by_cat.items():
        nums.sort()
        runs = []
        for n in nums:
            if runs and n == runs[-1][-1] + 1:
                runs[-1].append(n)
            else:
                runs.append([n])
        pieces = []
        for run in runs:
            if len(run) >= 3:
                pieces.append(f"{run[0]:02d}～{run[-1]:02d}")
            else:
                pieces.extend(f"{n:02d}" for n in run)
        parts.append(f"R-{cat}-" + "·".join(pieces))
    return ", ".join(parts)


# ---- git ----


def git(args, cwd):
    """(성공 여부, 표준 출력, 표준 오류). git을 돌리지 못했거나 시간이 다 됐으면 예외를 낸다."""
    left = GIT_BUDGET_SECONDS - (time.monotonic() - _STARTED)
    name = "git " + args[0]
    if left <= 0:
        raise RuntimeError(f"{name}을 부르기 전에 제한 시간이 다 됐다")
    # 오류 문구로 "리포가 아니다"를 가려내므로 git의 출력 언어를 고정한다.
    env = dict(os.environ, LC_ALL="C", LANGUAGE="C")
    try:
        r = subprocess.run(
            ["git", *args], cwd=str(cwd), env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=left
        )
    except FileNotFoundError:
        raise RuntimeError("git을 실행하지 못했다(PATH에 git이 없다)")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{name}이 제한 시간 안에 끝나지 않았다")
    return r.returncode == 0, r.stdout, r.stderr


def inside_work_tree(cwd: Path) -> bool:
    """git 리포의 작업 트리 안인가. 리포가 아닌 것과 git이 실패한 것을 구별한다.

    둘을 같게 보면 git이 고장 난 환경에서 룰이 빠진 것을 아무도 모른다.
    """
    ok, out, err = git(["rev-parse", "--is-inside-work-tree"], cwd)
    if ok:
        return out.strip() == "true"
    if "not a git repository" in err:
        return False
    reason = (err.strip().splitlines() or ["출력 없음"])[0]
    raise RuntimeError(f"git 리포인지 확인하지 못했다: {reason}")


def normalize_repo_key(url: str) -> str:
    """원격 URL을 리포 키로 바꾼다.

    스킴, 사용자 정보(토큰 포함), 포트, 끝의 `.git`과 `/`를 떼고 소문자로 만든다.
    `git@github.com:A/B.git`와 `https://github.com/a/b`가 모두 `github.com/a/b`가 된다.
    키는 세션에 들어가는 헤더에 적히므로 사용자 정보는 통째로 뗀다.
    경로(`/`로 시작)는 대소문자를 바꾸지 않는다. 설정 파일에 적힌 키도 이 함수를 거친다.
    """
    s = url.strip()
    m = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(.*)$", s)
    if m:
        host, slash, path = m.group(1).partition("/")
        host = host.rsplit("@", 1)[-1]
        host = re.sub(r":\d+$", "", host)  # 포트는 스킴이 있을 때만 뗀다
        s = host + slash + path
    else:
        head, slash, path = s.partition("/")
        if "@" in head:
            head = head.rsplit("@", 1)[-1]
        host, colon, first = head.partition(":")
        if colon:  # scp 꼴: host:path. 콜론 뒤는 포트가 아니라 경로다
            head = host + "/" + first if first else host
            s = head + slash + path if first else head + "/" + path
        else:
            s = head + slash + path
    s = re.sub(r"/{2,}", "/", s).rstrip("/")
    if s.lower().endswith(".git"):
        s = s[: -len(".git")].rstrip("/")
    return s if s.startswith("/") else s.lower()


def repo_key(cwd: Path) -> str:
    # `remote get-url`은 url.<base>.insteadOf를 풀어 준다. 줄임 꼴로 적은 원격도 실제 주소의 키가 된다.
    ok, out, _ = git(["remote", "get-url", "origin"], cwd)
    if ok and out.strip():
        return normalize_repo_key(out)
    # origin이 없으면 공통 git 폴더의 경로를 쓴다. 워크트리와 메인 체크아웃이 같은 값이 된다.
    ok, out, _ = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd)
    path = out.strip()
    if not ok or not path.startswith("/"):
        ok, out, _ = git(["rev-parse", "--git-common-dir"], cwd)
        if not ok:
            raise RuntimeError("리포 키를 구하지 못했다(git rev-parse --git-common-dir 실패)")
        path = os.path.abspath(os.path.join(str(cwd), out.strip()))
    return normalize_repo_key(path)


def tracked_doc_files(top: Path) -> list:
    """리포 루트에서 추적되는 `docs/` 아래 파일과 진입 파일. 무시된 파일은 워크트리에 없으므로 보지 않는다."""
    ok, out, _ = git(["ls-files", "-z", "--", "docs", *ENTRY_FILES], top)
    if not ok:
        raise RuntimeError("추적되는 파일 목록을 읽지 못했다(git ls-files 실패)")
    return [p for p in out.split("\0") if p]


def is_legacy_repo(top: Path, tracked) -> bool:
    """룰을 리포 문서에 복사해 둔 옛 방식 리포인가(설계 §11)."""
    if any(p.startswith("docs/") and p.rsplit("/", 1)[-1] == LOG_FILE for p in tracked):
        return True
    for name in ENTRY_FILES:  # AGENTS.md가 있으면 그것만, 없으면 CLAUDE.md를 본다
        if name in tracked:
            path = top / name
            return path.is_file() and bool(LOG_SECTION.search(path.read_text(encoding="utf-8", errors="replace")))
    return False


def judge_tags(key: str, tracked) -> dict:
    return {
        "gh": key.startswith("github.com/"),
        # docs/의 하위 폴더에 .md가 있어야 한다. docs/ 바로 아래의 파일만으로는 해당하지 않는다.
        "vault": any(p.startswith("docs/") and p.count("/") >= 2 and p.lower().endswith(".md") for p in tracked),
    }


# ---- 설정 ----


def config_path(home: Path) -> Path:
    # 환경 변수가 가리키는 Claude 설정 폴더를 따라가지 않는다.
    # 따라가면 프로필이 다른 오케스트레이터와 워커가 서로 다른 설정을 읽는다.
    return home / CONFIG_RELPATH


def _check_keys(obj, allowed, where):
    if not isinstance(obj, dict):
        raise ConfigError(f"`{where}`가 객체가 아니다")
    unknown = sorted(set(obj) - set(allowed))
    if unknown:
        raise ConfigError(f"`{where}`에 모르는 키가 있다: {', '.join(unknown)}")


def _check_entry(entry, where, allowed, catalog) -> dict:
    _check_keys(entry, allowed, where)
    out = {}
    if "enabled" in entry:
        if not isinstance(entry["enabled"], bool):
            raise ConfigError(f"`{where}.enabled`가 true·false가 아니다")
        out["enabled"] = entry["enabled"]
    if "skip" in entry:
        skip = entry["skip"]
        if not isinstance(skip, list) or not all(isinstance(i, str) for i in skip):
            raise ConfigError(f"`{where}.skip`이 룰 ID 문자열의 목록이 아니다")
        unknown = sorted(i for i in skip if i not in catalog["rules"] and i not in catalog["deleted"])
        if unknown:
            raise ConfigError(f"`{where}.skip`에 없는 룰 ID가 있다: {', '.join(unknown)}")
        out["skip"] = [i for i in skip if i in catalog["rules"]]
    if "tags" in entry:
        tags = entry["tags"]
        if not isinstance(tags, dict):
            raise ConfigError(f"`{where}.tags`가 객체가 아니다")
        unknown = sorted(set(tags) - set(JUDGED_TAGS))
        if unknown:
            raise ConfigError(f"`{where}.tags`에 모르는 태그가 있다: {', '.join(unknown)}")
        if not all(isinstance(v, bool) for v in tags.values()):
            raise ConfigError(f"`{where}.tags`의 값이 true·false가 아니다")
        out["tags"] = dict(tags)
    return out


def _no_duplicate_keys(pairs) -> dict:
    """같은 키가 두 번 나오면 JSON은 뒤의 값만 남긴다. 꺼 둔 리포 항목이 조용히 덮이지 않게 막는다."""
    out = {}
    for key, value in pairs:
        if key in out:
            raise ConfigError(f"같은 키가 두 번 나온다: {key}")
        out[key] = value
    return out


def load_config(path: Path, catalog) -> dict:
    """설정을 읽어 형식을 검사한다. 파일이 없으면 기본값(모든 리포에서 켬)이다.

    틀린 부분만 무시하고 읽지 않는다. 오타 하나로 함께 쓰는 리포에서 룰이 켜지기 때문이다.
    """
    # 끊어진 심볼릭 링크는 "파일이 없다"가 아니다. 없다고 보면 꺼 둔 리포에서 룰이 켜진다.
    if not os.path.lexists(str(path)):
        return {"default": {}, "repos": {}, "written": {}}
    try:
        raw = json.loads(read_text(path), object_pairs_hook=_no_duplicate_keys)
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"파일을 읽을 수 없다({type(e).__name__})")
    except ValueError as e:
        raise ConfigError(f"JSON으로 읽을 수 없다({e})")
    _check_keys(raw, ("default", "repos"), "맨 위")
    default = _check_entry(raw.get("default", {}), "default", ("enabled", "skip"), catalog)
    repos_raw = raw.get("repos", {})
    if not isinstance(repos_raw, dict):
        raise ConfigError("`repos`가 객체가 아니다")
    repos = {}
    written = {}
    for name, entry in repos_raw.items():
        key = normalize_repo_key(name)
        if key in repos:
            raise ConfigError(f"`repos`의 `{written[key]}`와 `{name}`이 같은 리포다")
        written[key] = name
        repos[key] = _check_entry(entry, f"repos.{name}", ("enabled", "skip", "tags"), catalog)
    # written: 정규화한 키 → 파일에 적힌 그대로의 키. 스킬이 기존 항목을 고칠 때 쓴다.
    return {"default": default, "repos": repos, "written": written}


# ---- 판정 ----


def resolve(cwd: Path, home: Path, catalog) -> dict:
    """세션이 열린 폴더를 보고 무엇을 낼지 정한다.

    state: none(꺼 둔 리포. 아무것도 내지 않는다) · config_error · legacy · ok
    """
    path = config_path(home)
    try:
        config = load_config(path, catalog)
    except ConfigError as e:
        return {"state": "config_error", "path": path, "reason": str(e)}
    key = repo_key(cwd)
    repo = config["repos"].get(key, {})
    if not repo.get("enabled", config["default"].get("enabled", True)):
        return {"state": "none"}
    ok, out, _ = git(["rev-parse", "--show-toplevel"], cwd)
    if not ok or not out.strip():
        raise RuntimeError("리포 루트를 구하지 못했다(git rev-parse --show-toplevel 실패)")
    top = Path(out.strip())
    tracked = tracked_doc_files(top)
    if is_legacy_repo(top, tracked):
        return {"state": "legacy"}
    tags = judge_tags(key, tracked)
    tags.update(repo.get("tags", {}))
    skipped, off_tags, excluded = exclusions(catalog, config["default"], repo, tags)
    return {"state": "ok", "key": key, "skipped": skipped, "off_tags": off_tags, "excluded": excluded}


def exclusions(catalog, default, repo, tags):
    """끈 룰(두 `skip`을 합친 것), 해당 없는 태그의 룰, 둘을 합친 따르지 않는 룰."""
    order = catalog["order"]
    skipped = sorted(set(default.get("skip", [])) | set(repo.get("skip", [])), key=order.index)
    off_tags = {}
    for tag in JUDGED_TAGS:
        if not tags[tag]:
            ids = [i for i in order if tag in catalog["rules"][i]["tags"] and i not in skipped]
            if ids:
                off_tags[tag] = ids
    excluded = set(skipped)
    for ids in off_tags.values():
        excluded.update(ids)
    return skipped, off_tags, excluded


def status(cwd: Path, home: Path, config_override: Path | None = None) -> dict:
    """스킬의 상태 보기. 훅과 같은 함수로 판정하되 중간에 끝내지 않고 아는 것을 모두 돌려준다.

    hook: 이 폴더에서 세션을 열면 훅이 무엇을 하는가. rules(룰을 넣는다) · off(꺼 둔 리포) ·
    legacy(옛 방식 안내만) · config_error(설정 오류 안내만) · not_repo(아무것도 내지 않는다)
    """
    out = {"folder": str(cwd), "in_repo": inside_work_tree(cwd)}
    if not out["in_repo"]:
        out["hook"] = "not_repo"
        return out
    catalog = load_catalog()
    order = catalog["order"]
    path = config_override if config_override is not None else config_path(home)
    out.update(version=catalog["version"], plugin_version=catalog["plugin_version"], rules_dir=str(RULES_DIR))
    ok, top_out, _ = git(["rev-parse", "--show-toplevel"], cwd)
    if not ok or not top_out.strip():
        raise RuntimeError("리포 루트를 구하지 못했다(git rev-parse --show-toplevel 실패)")
    top = Path(top_out.strip())
    key = repo_key(cwd)
    tracked = tracked_doc_files(top)
    out.update(root=str(top), key=key)
    config_info = {"path": str(path), "exists": os.path.lexists(str(path)), "error": None, "entry_key": None}
    out["config"] = config_info
    try:
        config = load_config(path, catalog)
    except ConfigError as e:
        config_info["error"] = str(e)
        config = None
    evidence = [p for p in tracked if p.startswith("docs/") and p.rsplit("/", 1)[-1] == LOG_FILE]
    for name in ENTRY_FILES:
        if name in tracked:
            text = (top / name).read_text(encoding="utf-8", errors="replace") if (top / name).is_file() else ""
            if LOG_SECTION.search(text):
                evidence.append(f"{name}의 「공통 룰 적용 기록」 절")
            break
    out["legacy"] = is_legacy_repo(top, tracked)
    out["legacy_evidence"] = evidence
    if out["legacy"] != bool(evidence):  # 훅의 판정과 근거 목록이 따로 계산되므로 어긋나면 알린다
        raise RuntimeError("옛 방식 판정과 근거 목록이 어긋난다")
    judged = judge_tags(key, tracked)
    repo = {}
    if config is not None:
        repo = config["repos"].get(key, {})
        config_info["entry_key"] = config["written"].get(key)
        if "enabled" in repo:
            out["enabled"], out["enabled_from"] = repo["enabled"], "repo"
        elif "enabled" in config["default"]:
            out["enabled"], out["enabled_from"] = config["default"]["enabled"], "default"
        else:
            out["enabled"], out["enabled_from"] = True, "built_in"
    overrides = repo.get("tags", {})
    tags = {t: overrides.get(t, judged[t]) for t in JUDGED_TAGS}
    out["tags"] = {t: {"judged": judged[t], "override": overrides.get(t), "value": tags[t]} for t in JUDGED_TAGS}
    if config is None:
        out["hook"] = "config_error"
        return out
    skipped, off_tags, excluded = exclusions(catalog, config["default"], repo, tags)
    out["skip"] = {"default": config["default"].get("skip", []), "repo": repo.get("skip", [])}
    out["off_tags"] = off_tags
    out["excluded"] = sorted(excluded, key=order.index)
    out["hook"] = "off" if not out["enabled"] else "legacy" if out["legacy"] else "rules"
    return out


# ---- 출력 ----


def build_always(catalog, res) -> str:
    version = catalog["version"]
    lines = [
        f"# {ALWAYS_TITLE} (공통 룰 v{version})",
        "",
        f"같은 대화에 앞서 들어온 「{ALWAYS_TITLE}」이 있으면 이것이 대체한다. "
        f"나머지 룰과 이 리포의 설정은 함께 들어온 「{INDEX_TITLE}」에 있다. "
        "안내가 보이지 않으면 사용자에게 알린다.",
    ]
    for rule in catalog["always"]["rules"]:
        if rule["id"] not in res["excluded"]:
            lines += ["", rule["text"]]
    return "\n".join(lines) + "\n"


def build_index(catalog, res) -> str:
    order = catalog["order"]
    excluded = res["excluded"]
    always_ids = [r["id"] for r in catalog["always"]["rules"]]
    lines = [
        f"# {INDEX_TITLE} (공통 룰 v{catalog['version']}, 플러그인 {catalog['plugin_version']})",
        "",
        f"같은 대화에 앞서 들어온 「{INDEX_TITLE}」가 있으면 이 안내가 대체한다. "
        f"상시 룰({fmt_ids(always_ids, order)})은 「{ALWAYS_TITLE}」이라는 다른 글로 함께 들어온다. "
        "상시 룰이 보이지 않으면 사용자에게 알린다.",
        "",
        f"- 이 리포의 키: `{res['key']}`",
    ]
    if res["skipped"]:
        lines.append(f"- 이 리포에서 끈 룰: {fmt_ids(res['skipped'], order)}. 묶음 본문에 있어도 따르지 않는다.")
    for tag, ids in res["off_tags"].items():
        lines.append(
            f"- 이 리포에 해당하지 않는 태그 `[{tag}]`의 룰: {fmt_ids(ids, order)}. 묶음 본문에 있어도 따르지 않는다."
        )
    if not excluded:
        lines.append("- 이 리포에서 끄거나 빠진 룰은 없다.")
    else:
        # 사용자 결정(2026-12-21): 끈 룰을 다른 룰이 단계로 가리키면 건너뛰고 보고에 적는다
        lines.append(
            "- 다른 룰이 위의 따르지 않는 룰을 절차의 한 단계로 가리키면 그 단계는 건너뛰고, "
            "건너뛴 것을 완료 보고(워커는 `worker_done`)에 적는다."
        )
    shown = []
    for bundle in catalog["bundles"]:
        rules = [r for r in bundle["rules"] if r["id"] not in excluded]
        if rules:
            shown.append((bundle, rules))
    lines += [
        "",
        "## 묶음을 여는 방법",
        "",
        "상시 룰이 아닌 룰은 아래 폴더에 묶음 파일로 있다. 아래 표의 「여는 때」에 해당하면 그 일을 하기 전에 그 묶음 파일을 읽는다. 한 줄 수정처럼 작은 요청도 같다. "
        "룰 하나만 필요하면 그 룰만 찾아 읽어도 된다. 읽기가 실패하면 사용자에게 알린다. "
        "컨텍스트가 요약되면 읽어 둔 묶음은 대화에서 사라진다. 여는 때에 다시 해당하면 다시 읽는다.",
        "",
        f"폴더: `{RULES_DIR}`",
        "",
        "| 묶음 | 파일 | 여는 때 |",
        "|---|---|---|",
    ]
    for bundle, _ in shown:
        lines.append(f"| {bundle['meta']['bundle']} | `{bundle['file']}` | {bundle['meta']['when']} |")
    lines += [
        "",
        "## 버전이 어긋났을 때",
        "",
        "- 워커: 받은 프롬프트 첫머리(스펙 머리말, R-SPEC-01)에 적힌 공통 룰 버전이 이 안내의 버전과 다르면 일은 계속하고, "
        "`worker_done`에 두 버전을 적는다. 버전이 적혀 있지 않으면 아무것도 하지 않는다.",
        "- 오케스트레이터: `worker_done`에 버전이 다르다고 적혀 있으면 사용자에게 알린다. 세션을 새로 띄울지는 사용자가 정한다.",
        "",
        "## 묶음별 룰",
    ]
    for bundle, rules in shown:
        lines += ["", f"### {bundle['meta']['bundle']}"]
        lines += [f"- {r['id']} {r['title']}" for r in rules]
    return "\n".join(lines) + "\n"


def build_subagent(catalog, res) -> str:
    excluded = res["excluded"]
    parts = [f"공통 룰 v{catalog['version']}(서브에이전트용). 너는 서브에이전트다."]
    if "R-ROLE-12" not in excluded:
        parts.append(SUBAGENT_ROLE)
    if "R-BASE-04" not in excluded:
        parts.append(SUBAGENT_KOREAN)
    parts.append(f"다른 공통 룰이 필요하면 `{RULES_DIR / ALWAYS_FILE}`를 읽는다.")
    if excluded:
        parts.append(f"이 리포에서 따르지 않는 룰: {fmt_ids(excluded, catalog['order'])}.")
    return " ".join(parts)


def build(mode: str, cwd: Path, home: Path) -> str:
    # 리포가 아니면 카탈로그를 읽기 전에 끝낸다. 묶음 파일이 깨져도 리포 밖의 세션에는 아무것도 내지 않는다.
    if not inside_work_tree(cwd):
        return ""
    catalog = load_catalog()
    res = resolve(cwd, home, catalog)
    state = res["state"]
    if state == "ok":
        return {"always": build_always, "index": build_index, "subagent": build_subagent}[mode](catalog, res)
    # 두 SessionStart 훅이 같은 판정을 하므로 안내는 index만 낸다. 서브에이전트에게는 메인 세션이 이미 알렸다.
    if mode != "index":
        return ""
    if state == "config_error":
        return (
            f"공통 룰 설정 파일을 읽지 못해 룰을 넣지 않았다: `{res['path']}`, {res['reason']}. 사용자에게 알린다."
        )
    if state == "legacy":
        return (
            "이 리포는 공통 룰을 문서에 복사해 둔 옛 방식이다. 리포 문서의 룰을 따른다. "
            "옮기려면 `/common-rules`로 마이그레이션한다."
        )
    return ""


def session_dir() -> Path:
    """세션을 연 폴더. 이 폴더로 리포를 판정한다.

    세션이 도중에 다른 폴더로 옮겨도 판정이 바뀌지 않게 현재 폴더보다 `CLAUDE_PROJECT_DIR`을 먼저 쓴다.
    현재 폴더로 판정하면 요약 뒤의 재주입이나 서브에이전트용 문자열이 세션을 시작할 때의 헤더와 갈린다.
    리포가 아닌 폴더에 가 있을 때 요약이 돌면 룰이 조용히 사라진다.
    """
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project and os.path.isdir(project):
        return Path(project)
    return Path.cwd()


FAILURE = {
    "always": "공통 룰(상시 룰)을 불러오지 못했다: {reason}. 사용자에게 알린다.",
    "index": "공통 룰(안내)을 불러오지 못했다: {reason}. 사용자에게 알린다.",
    "subagent": "공통 룰(서브에이전트용)을 불러오지 못했다: {reason}. 이 사실을 결과에 적어 돌려준다.",
}


def main_status(argv) -> int:
    """훅이 아니므로 훅 출력 꼴을 따르지 않는다. 실패하면 오류를 JSON으로 내고 종료 코드 1."""
    try:
        args, config_override = list(argv[2:]), None
        if "--config" in args:
            i = args.index("--config")
            if i + 1 >= len(args):
                raise ValueError("--config 뒤에 경로가 없다")
            config_override = Path(os.path.abspath(args[i + 1]))
            if not config_override.is_file():
                # 없는 후보를 "설정 파일 없음"으로 읽으면 잘못 적은 경로가 무엇이든 통과시킨다
                raise ValueError(f"--config 파일이 없다: {config_override}")
            del args[i : i + 2]
        if len(args) > 1:
            raise ValueError(f"인자가 너무 많다: {args}")
        cwd = Path(os.path.abspath(args[0])) if args else session_dir()
        if not cwd.is_dir():
            # 없는 폴더에서 git을 부르면 "git이 없다"로 잘못 보고된다
            raise ValueError(f"폴더가 없다: {cwd}")
        result, code = status(cwd, Path.home(), config_override), 0
    except Exception as e:
        result, code = {"error": " ".join(f"{type(e).__name__}: {e}".split())}, 1
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8", errors="replace"))
    sys.stdout.buffer.write(b"\n")
    return code


def main(argv) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode == "status":
        return main_status(argv)
    try:
        if mode not in EVENTS:
            raise ValueError(f"모르는 실행 인자 {mode!r}")
        text = build(mode, session_dir(), Path.home())
    except Exception as e:  # 조용히 실패하면 룰이 빠진 것을 아무도 모른다
        reason = " ".join(f"{type(e).__name__}: {e}".split())[:300]
        text = FAILURE.get(mode, FAILURE["index"]).format(reason=reason)
    if text:
        payload = {"hookSpecificOutput": {"hookEventName": EVENTS.get(mode, "SessionStart"), "additionalContext": text}}
        # 한글을 \u로 바꾸지 않는다. 훅 출력의 글자 수 상한을 여섯 배로 쓰게 된다.
        sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8", errors="replace"))
        sys.stdout.buffer.write(b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
