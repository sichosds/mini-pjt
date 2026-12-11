"""위키 키트 시험(표준 라이브러리 unittest). 임시 git 레포(위키·소스)와 가짜 gh 로 돌린다. 네트워크·모델을 쓰지 않는다.

실행: python -m unittest discover -s wiki_kit/tests   (git 이 PATH 에 있어야 한다)
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "tools"))
sys.path.insert(0, str(KIT))

import install  # noqa: E402
import wiki_lint  # noqa: E402
import wiki_prs  # noqa: E402
import wiki_stale  # noqa: E402
import wiki_coverage  # noqa: E402
import wiki_speculation  # noqa: E402

for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@example.com"}.items():
    os.environ.setdefault(k, v)


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode("utf-8").strip()


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")


GOOD = """
---
title: 결재 흐름
tags: [결재]
status: verified
sources: [app/approval.py]
verified_commit: {sha}
updated: 2026-12-11
---
# 결재 흐름

결재 처리 범위.

## 개요
근거 없이 써도 되는 섹션.

## 결재선은 설정 파일이 정한다
결재선은 부서장 다음 인사팀이다.
- 근거: `app/approval.py:2`, PR #12

## 반려 후 재신청
> [!추측] 반려된 신청은 새로 만들어야 한다. 확인할 곳: app/approval.py
"""


class KitTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="wikikit-"))
        base = self.base
        self.src, self.wiki = base / "src", base / "wiki"
        write(self.src / "app" / "approval.py", "def approve():\n    return '부서장 → 인사팀'\n")
        write(self.src / "app" / "leave.py", "def leave():\n    pass\n")
        sh(self.src.parent, "init", "-q", str(self.src))
        sh(self.src, "add", ".")
        sh(self.src, "commit", "-qm", "init")
        self.sha = sh(self.src, "rev-parse", "HEAD")
        sh(base, "init", "-q", str(self.wiki))
        install.install(self.wiki)
        cfg = json.loads((self.wiki / ".wiki-kit" / "config.json").read_text(encoding="utf-8"))
        cfg.update({"source_repo": "org/src", "source_path": str(self.src)})
        (self.wiki / ".wiki-kit" / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        write(self.wiki / "index.md", "# 목차\n- [[approval]]\n")
        write(self.wiki / "log.md", "# 로그\n\n## [2026-12-01] page | 시작\n")
        write(self.wiki / "pages" / "approval.md", GOOD.format(sha=self.sha[:7]))
        sh(self.wiki, "add", ".")
        sh(self.wiki, "commit", "-qm", "wiki")

    def tearDown(self) -> None:
        def unlock(func, path, _exc):  # Windows: git 객체 파일은 읽기 전용이라 권한을 풀고 지운다
            os.chmod(path, stat.S_IWRITE)
            func(path)

        shutil.rmtree(self.base, onerror=unlock)

    def codes(self, **kw):
        rep, _ = wiki_lint.lint(self.wiki, **kw)
        return [(lvl, path, code) for lvl, path, _, code, _ in rep.items], rep


class InstallTests(KitTestBase):
    def test_install_is_safe_and_idempotent(self) -> None:
        self.assertTrue((self.wiki / ".claude" / "rules" / "wiki-kit.md").exists())
        self.assertFalse((self.wiki / "CLAUDE.md").exists())  # 위키의 CLAUDE.md 는 만들지도 건드리지도 않는다
        r = install.install(self.wiki)
        self.assertEqual((r["copied"], r["skipped"], r["config_created"]), ([], [], False))
        rules = self.wiki / ".claude" / "rules" / "wiki-kit.md"
        rules.write_text("사용자가 고친 규약", encoding="utf-8")
        self.assertEqual(install.install(self.wiki)["skipped"], [".claude/rules/wiki-kit.md"])
        cfg_before = (self.wiki / ".wiki-kit" / "config.json").read_bytes()
        r = install.install(self.wiki, force=True)
        self.assertIn(".claude/rules/wiki-kit.md", r["copied"])
        self.assertEqual((self.wiki / ".wiki-kit" / "config.json").read_bytes(), cfg_before)  # 설정은 --force 에도 그대로


class LintTests(KitTestBase):
    def test_good_page_passes(self) -> None:
        items, rep = self.codes(all_pages=True)
        self.assertEqual(rep.errors, 0, items)
        self.assertEqual(rep.warnings, 0, items)

    def test_finds_format_errors(self) -> None:
        write(self.wiki / "pages" / "bad.md", """
        ---
        title: 나쁜 페이지
        status: verified
        sources: []
        updated: 2026/12/11
        ---
        # 나쁜 페이지
        # 두 번째 제목

        ## 근거 없음
        이건 아마 이렇게 동작한다.

        ## 빈 섹션

        ## 없는 파일
        사실.
        - 근거: `app/none.py:3`, `app/approval.py:99`, 뭔가

        [[없는 페이지]]
        """)
        items, rep = self.codes()
        errs = {c for lvl, p, c in items if lvl == "error" and p == "pages/bad.md"}
        self.assertEqual(errs, {"frontmatter", "h1", "no_evidence", "empty_section", "evidence"})
        msgs = [m for lvl, p, _, c, m in rep.items if c == "evidence" and lvl == "error"]
        self.assertTrue(any("app/none.py" in m for m in msgs) and any("2줄" in m for m in msgs))
        warns = {c for lvl, p, c in items if lvl == "warning"}
        self.assertTrue({"speculation", "broken_link", "evidence", "not_in_index"} <= warns)

    def test_changed_mode_checks_only_touched_pages(self) -> None:
        write(self.wiki / "pages" / "legacy.md", "# 옛 페이지\n\n## 형식 없음\n그냥 글\n")
        sh(self.wiki, "add", ".")
        sh(self.wiki, "commit", "-qm", "legacy")
        items, rep = self.codes()
        self.assertEqual(rep.items, [])  # 손대지 않은 옛 페이지는 막지 않는다
        p = self.wiki / "pages" / "legacy.md"
        p.write_text(p.read_text(encoding="utf-8") + "추가\n", encoding="utf-8")
        items, rep = self.codes()
        self.assertIn(("error", "pages/legacy.md", "frontmatter"), items)  # 손대면 틀에 맞춰야 한다
        sh(self.wiki, "commit", "-qam", "touch")
        items, rep = self.codes(base="HEAD~1")  # 커밋한 뒤에도 기준 ref 로 확인
        self.assertIn(("error", "pages/legacy.md", "frontmatter"), items)

    def test_rule_ids_must_not_change(self) -> None:
        p = self.wiki / "pages" / "approval.md"
        text = p.read_text(encoding="utf-8").replace("## 결재선은", "## FD-APV-001 결재선은")
        p.write_text(text, encoding="utf-8")
        sh(self.wiki, "commit", "-qam", "id")
        p.write_text(text.replace("FD-APV-001", "FD-APV-009"), encoding="utf-8")
        self.assertIn(("error", "pages/approval.md", "id_changed"), self.codes()[0])
        p.write_text(text.replace("## FD-APV-001 결재선은 설정 파일이 정한다", "## 다른 제목"), encoding="utf-8")
        self.assertIn(("warning", "pages/approval.md", "id_removed"), self.codes()[0])

    def test_log_lines(self) -> None:
        log = self.wiki / "log.md"
        log.write_text(log.read_text(encoding="utf-8") + "## 2026-12-11 아무렇게나\n## [2026-12-11] sync-pr | #3\n"
                       "## [2026-12-11] sync-pr | #3, #4 | until 2026-12-10T09:12:00Z\n", encoding="utf-8")
        items, rep = self.codes()
        self.assertEqual([c for lvl, p, c in items if p == "log.md" and lvl == "error"], ["log", "log"])


class StaleTests(KitTestBase):
    def test_marks_only_pages_whose_sources_changed(self) -> None:
        write(self.wiki / "pages" / "leave.md", GOOD.format(sha=self.sha[:7]).replace("app/approval.py]", "app/leave.py]")
              .replace("title: 결재 흐름", "title: 휴가"))
        write(self.wiki / "pages" / "old.md", GOOD.format(sha="abcdef1"))
        (self.src / "app" / "approval.py").write_text("def approve():\n    return '바뀜'\n", encoding="utf-8")
        sh(self.src, "commit", "-qam", "change")
        r = wiki_stale.find_stale(self.wiki)
        self.assertEqual([x["page"] for x in r["stale"]], ["pages/approval.md"])
        self.assertEqual([x["page"] for x in r["unknown"]], ["pages/old.md"])  # 모르는 커밋은 판단 불가로 알린다
        before = (self.wiki / "pages" / "approval.md").read_text(encoding="utf-8")
        self.assertEqual(wiki_stale.mark_stale(self.wiki, ["pages/approval.md"]), 1)
        after = (self.wiki / "pages" / "approval.md").read_text(encoding="utf-8")
        self.assertEqual(after, before.replace("status: verified", "status: stale"))  # 그 한 줄만 바뀐다
        self.assertEqual(wiki_stale.find_stale(self.wiki)["already"], ["pages/approval.md"])


class PrsTests(KitTestBase):
    def test_lists_prs_since_last_sync_with_page_candidates(self) -> None:
        fake = self.base / "fake_gh.py"
        data = {"list": [{"number": 3, "title": "옛 PR", "mergedAt": "2026-12-09T00:00:00Z", "url": "u3"},
                         {"number": 5, "title": "결재 수정", "mergedAt": "2026-12-10T10:00:00Z", "url": "u5"},
                         {"number": 6, "title": "새 모듈", "mergedAt": "2026-12-11T01:00:00Z", "url": "u6"}],
                "files": {"5": ["app/approval.py"], "6": ["app/report.py", "app/leave.py"]}}
        fake.write_text("import json, sys\nd = json.loads(%r)\na = sys.argv[1:]\n"
                        "print(json.dumps(d['list'] if a[:2] == ['pr', 'list'] else {'files': [{'path': p} for p in d['files'][a[2]]]}))\n"
                        % json.dumps(data), encoding="utf-8")
        cfg_p = self.wiki / ".wiki-kit" / "config.json"
        cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
        cfg["gh_command"] = [sys.executable, str(fake)]
        cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
        log = self.wiki / "log.md"
        log.write_text(log.read_text(encoding="utf-8") + "## [2026-12-09] sync-pr | #3 | until 2026-12-09T00:00:00Z\n", encoding="utf-8")
        since = wiki_prs.last_sync(self.wiki, wiki_prs.load_config(self.wiki))
        self.assertEqual(since, "2026-12-09T00:00:00Z")
        r = wiki_prs.collect(self.wiki, since)
        self.assertEqual([p["number"] for p in r["prs"]], [5, 6])  # 기준 시각과 같은 PR #3 은 제외
        self.assertEqual(r["prs"][0]["pages"], ["pages/approval.md"])
        self.assertEqual(sorted(r["uncovered"]), ["app/leave.py", "app/report.py"])
        self.assertTrue(r["log_line"].endswith("sync-pr | #5, #6 | until 2026-12-11T01:00:00Z"))
        rep = wiki_lint.Report()
        wiki_lint.lint_log("log.md", [(1, r["log_line"])], wiki_prs.load_config(self.wiki), rep)
        self.assertEqual(rep.items, [])  # 제안한 로그 줄은 점검을 통과한다


class CoverageTests(KitTestBase):
    def test_sources_and_evidence_count_and_excludes_apply(self) -> None:
        write(self.src / "app" / "__init__.py", "")
        write(self.src / "app" / "report.py", "def report():\n    pass\n")
        write(self.src / "tests" / "test_app.py", "def test():\n    pass\n")
        write(self.src / "README.md", "# 소스\n")
        sh(self.src, "add", ".")
        sh(self.src, "commit", "-qm", "more")
        write(self.wiki / "pages" / "leave.md", """
            ---
            title: 휴가
            tags: [휴가]
            status: draft
            sources: [app/gone.py]
            updated: 2026-12-11
            ---
            # 휴가

            ## 휴가 함수
            휴가 처리.
            - 근거: `app/leave.py:1`
            """)
        r = wiki_coverage.coverage(self.wiki)
        self.assertEqual(r["files"], 3)  # approval·leave·report (테스트·README·__init__.py 제외)
        self.assertEqual(r["covered"], 2)  # approval 은 sources, leave 는 근거 인용으로
        self.assertEqual(r["uncovered"], ["app/report.py"])
        self.assertEqual(r["folders"]["app/"], {"files": 3, "covered": 2})
        self.assertEqual(r["dangling_sources"], {"pages/leave.md": ["app/gone.py"]})
        self.assertIn("app/report.py", wiki_coverage.format_text(r))
        self.assertEqual(r["covered_by"]["app/leave.py"], ["pages/leave.md"])
        html = wiki_coverage.to_html(r, "wiki")
        self.assertIn("report.py", html)
        self.assertIn("app/gone.py", html)  # 소스에 없는 sources
        self.assertNotIn("src=", html)  # 외부 자원 없음
        path = wiki_coverage.H.write_report(self.wiki, "coverage", html)
        self.assertEqual(path, self.wiki / ".wiki-kit" / "reports" / "coverage.html")
        self.assertIn("reports/", (self.wiki / ".wiki-kit" / ".gitignore").read_text(encoding="utf-8"))
        self.assertNotIn(".wiki-kit/reports", sh(self.wiki, "status", "--porcelain", "--untracked-files=all"))  # 커밋 대상이 아니다


class SpeculationBoardTests(KitTestBase):
    def test_counts_age_from_git_and_stale_pages(self) -> None:
        from datetime import date

        old = self.wiki / "pages" / "old.md"
        write(old, """
            ---
            title: 옛 페이지
            tags: [옛]
            status: draft
            sources: [app/leave.py]
            updated: 2026-09-01
            ---
            # 옛 페이지

            ## 휴가 승인
            > [!추측] 휴가는 팀장이 승인하는 것 같다.

            ## 휴가 취소
            > [!추측] 취소는 하루 전까지 된다.

            ```markdown
            > [!추측] 코드 블록 안은 세지 않는다
            ```
            """)
        env = dict(os.environ, GIT_AUTHOR_DATE="2026-09-01T10:00:00", GIT_COMMITTER_DATE="2026-09-01T10:00:00")
        subprocess.run(["git", "add", "."], cwd=str(self.wiki), check=True)
        subprocess.run(["git", "commit", "-qm", "old"], cwd=str(self.wiki), check=True, env=env)
        approval = self.wiki / "pages" / "approval.md"
        approval.write_text(approval.read_text(encoding="utf-8").replace("status: verified", "status: stale")
                            + "\n## 새 추측\n> [!추측] 아직 커밋하지 않은 추측\n", encoding="utf-8")
        r = wiki_speculation.board(self.wiki, today=date(2026, 12, 11))
        pages = {p["page"]: p for p in r["pages"]}
        self.assertEqual(list(pages), ["pages/old.md", "pages/approval.md"])  # 오래된 추측이 있는 페이지가 먼저
        self.assertEqual((pages["pages/old.md"]["count"], pages["pages/old.md"]["oldest_days"]), (2, 101))
        self.assertEqual(pages["pages/old.md"]["items"][0]["section"], "휴가 승인")
        self.assertEqual(pages["pages/approval.md"]["status"], "stale")
        self.assertEqual(pages["pages/approval.md"]["count"], 2)
        self.assertEqual(r["totals"]["speculations"], 4)
        self.assertEqual(r["totals"]["over_90d"], 2)
        self.assertEqual(r["totals"]["status"], {"draft": 1, "stale": 1})
        text = wiki_speculation.format_text(r, detail=True, older_than=30)
        self.assertIn("pages/old.md:11 [휴가 승인] 101일", text)
        self.assertNotIn("아직 커밋하지 않은", text)
        approval.write_text(approval.read_text(encoding="utf-8") + "> [!추측] <script>alert(1)</script> 는 글자로\n", encoding="utf-8")
        html = wiki_speculation.to_html(wiki_speculation.board(self.wiki, today=date(2026, 12, 11)), "wiki")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("pages/old.md:11", html)
        self.assertIn('badge--red">101일', html)  # 90일 넘은 추측은 빨간 배지
        self.assertIn("default-src 'none'", html)


if __name__ == "__main__":
    unittest.main()
