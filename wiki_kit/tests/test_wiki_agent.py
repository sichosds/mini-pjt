"""사내 LLM 위키 에이전트 시험. 가짜 OpenAI 호환 서버(정해 둔 순서대로 답함)와 임시 git 레포로 돌린다. 네트워크 밖으로 나가지 않는다.

실행: python -m unittest discover -s wiki_kit/tests
"""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from test_wiki_kit import KitTestBase, write  # 같은 폴더(discover 가 경로에 넣는다)

import wiki_agent  # noqa: E402
from wiki_agent_tools import WikiTools  # noqa: E402
from wikikit_llm import ChatClient, LLMError, chat_url, parse_json_calls  # noqa: E402

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"


def call(name: str, **args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}


class FakeLLM:
    """정해 둔 답을 순서대로 돌려주는 OpenAI 호환 서버. 마지막 답은 계속 반복한다."""

    def __init__(self, script, status: int = 200) -> None:
        self.script, self.status, self.requests = script, status, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                outer.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                step = outer.script[min(len(outer.requests) - 1, len(outer.script) - 1)]
                msg = step(body) if callable(step) else step
                data = json.dumps({"choices": [{"message": msg}]} if outer.status == 200 else {"error": "x"}).encode("utf-8")
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class AgentTestBase(KitTestBase):
    def use_llm(self, script, tool_mode: str = "native", **agent):
        self.llm = FakeLLM(script)
        self.addCleanup(self.llm.close)
        p = self.wiki / ".wiki-kit" / "config.json"
        cfg = json.loads(p.read_text(encoding="utf-8"))
        cfg["llm"] = {"endpoint": self.llm.url, "model": "m", "tool_mode": tool_mode, "max_retries": 0}
        cfg["agent"] = agent
        p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        os.environ["WIKI_LLM_API_KEY"] = "test-key"
        self.addCleanup(os.environ.pop, "WIKI_LLM_API_KEY", None)

    def run_agent(self, task="추측을 코드로 확인해 줘"):
        return wiki_agent.run_agent(self.wiki, task, log_path=self.wiki / ".wiki-kit" / "runs" / "t.jsonl", out=lambda *_: None)


SPEC = "> [!추측] 반려된 신청은 새로 만들어야 한다. 확인할 곳: app/approval.py"
FACT = "반려된 신청은 새로 만든다.\n- 근거: `app/approval.py:2`"


class AgentFlowTests(AgentTestBase):
    def test_native_flow_edits_page_and_finishes(self) -> None:
        self.use_llm([call("read_page", path="pages/approval.md"), call("read_source", path="app/approval.py"),
                      call("edit_page", path="pages/approval.md", old_text=SPEC, new_text=FACT),
                      call("finish", report="추측 1건을 사실로 바꿨습니다")])
        r = self.run_agent()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["changed"], ["pages/approval.md"])
        self.assertIn("- 근거: `app/approval.py:2`", (self.wiki / "pages" / "approval.md").read_text(encoding="utf-8"))
        first = self.llm.requests[0]
        self.assertTrue(first["path"].endswith("/v1/chat/completions"))
        self.assertEqual(first["headers"]["Authorization"], "Bearer test-key")
        self.assertIn("위키 작성 규약", first["body"]["messages"][0]["content"])  # 규약이 시스템 프롬프트
        self.assertIn("finish", [t["function"]["name"] for t in first["body"]["tools"]])
        tool_msgs = [m for m in self.llm.requests[2]["body"]["messages"] if m["role"] == "tool"]
        self.assertIn("부서장", tool_msgs[-1]["content"])  # 소스 내용이 도구 결과로 갔다
        log = (self.wiki / ".wiki-kit" / "runs" / "t.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("test-key", log)  # 실행 기록에 API 키가 없다

    def test_finish_is_refused_while_lint_errors_remain(self) -> None:
        good = (self.wiki / "pages" / "approval.md").read_text(encoding="utf-8").replace("결재 흐름", "새 페이지")
        self.use_llm([call("write_page", path="pages/new.md", content="# 새 페이지\n\n## 사실\n그냥 씀\n"),
                      call("finish", report="끝"),
                      call("write_page", path="pages/new.md", content=good, overwrite=True),
                      call("edit_page", path="index.md", old_text="- [[approval]]", new_text="- [[approval]]\n- [[new]]"),
                      call("finish", report="고쳐서 끝")])
        r = self.run_agent("새 페이지 만들어 줘")
        self.assertTrue(r["ok"], r)
        msgs = self.llm.requests[1]["body"]["messages"]
        self.assertIn("오류", msgs[-1]["content"])  # 쓰자마자 점검 결과(오류)가 돌아갔다
        refused = self.llm.requests[2]["body"]["messages"][-1]["content"]
        self.assertIn("finish 거부", refused)
        self.assertEqual(r["report"], "고쳐서 끝")

    def test_gives_up_after_retries_and_step_limit(self) -> None:
        self.use_llm([call("write_page", path="pages/bad.md", content="# 나쁨\n\n## 사실\n근거 없음\n"), call("finish", report="끝")],
                     finish_retries=1)
        r = self.run_agent()
        self.assertFalse(r["ok"])
        self.assertIn("점검 오류", r["reason"])
        self.use_llm([call("list_pages")], max_steps=3)
        r = self.run_agent()
        self.assertFalse(r["ok"])
        self.assertIn("상한", r["reason"])

    def test_json_mode_for_models_without_tool_calling(self) -> None:
        block = lambda name, **a: {"role": "assistant", "content": "확인합니다.\n```json\n" + json.dumps({"tool": name, "args": a}, ensure_ascii=False) + "\n```"}  # noqa: E731
        self.use_llm([block("search_wiki", query="[!추측]"), block("finish", report="확인만 했습니다")], tool_mode="json")
        r = self.run_agent()
        self.assertTrue(r["ok"], r)
        body = self.llm.requests[1]["body"]
        self.assertNotIn("tools", body)
        self.assertIn("도구 호출 방법", body["messages"][0]["content"])
        self.assertTrue(any(m["role"] == "user" and "[도구 결과: search_wiki]" in m["content"] for m in body["messages"]))
        self.assertNotIn("tool", {m["role"] for m in body["messages"]})


class ToolGuardTests(AgentTestBase):
    def test_write_and_read_limits(self) -> None:
        t = WikiTools(self.wiki)
        self.assertIn("쓸 수 없습니다", t.call("edit_page", {"path": ".claude/rules/wiki-kit.md", "old_text": "위키", "new_text": "x"}))
        self.assertIn("쓸 수 없습니다", t.call("write_page", {"path": ".wiki-kit/x.md", "content": "x"}))
        self.assertIn("상대 경로", t.call("write_page", {"path": "../escape.md", "content": "x"}))
        self.assertIn("상대 경로", t.call("read_source", {"path": "../../etc/passwd"}))
        self.assertIn("append_log", t.call("edit_page", {"path": "log.md", "old_text": "로그", "new_text": "x"}))
        self.assertIn("이미 있습니다", t.call("write_page", {"path": "pages/approval.md", "content": "x"}))
        self.assertIn("쓰지 않았습니다", t.call("append_log", {"line": "## [2026-12-11] sync-pr | #1"}))
        self.assertIn("추가했습니다", t.call("append_log", {"line": "## [2026-12-11] verify | 페이지 1개"}))
        self.assertIn("알 수 없는 도구", t.call("rm_rf", {}))
        self.assertIn("인자가 맞지 않습니다", t.call("read_page", {"nope": 1}))
        self.assertIn("app/approval.py:2:", t.call("grep_source", {"pattern": "부서장"}))
        self.assertEqual(t.call("source_head", {}), self.sha)
        self.assertEqual(t.changed, {"log.md"})

    def test_edit_page_handles_crlf_pages(self) -> None:
        p = self.wiki / "pages" / "approval.md"
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))  # Windows 에서 저장한 페이지
        t = WikiTools(self.wiki)
        out = t.call("edit_page", {"path": "pages/approval.md", "old_text": "## 반려 후 재신청\n" + SPEC, "new_text": "## 반려 후 재신청\n" + FACT})
        self.assertIn("오류 0", out)
        raw = p.read_bytes()
        self.assertIn("- 근거: `app/approval.py:2`\r\n".encode("utf-8"), raw)
        self.assertNotIn(b"\r\r", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))  # 줄바꿈 방식이 섞이지 않는다


class ClientTests(unittest.TestCase):
    def test_url_and_errors(self) -> None:
        self.assertEqual(chat_url("http://h/v1/"), "http://h/v1/chat/completions")
        self.assertEqual(chat_url("http://h/v1/chat/completions"), "http://h/v1/chat/completions")
        self.assertEqual(parse_json_calls('글\n```json\n{"tool": "a", "args": {"x": 1}}\n```\n```json\n깨짐\n```')[0]["args"], {"x": 1})
        srv = FakeLLM([{}], status=401)
        try:
            c = ChatClient({"endpoint": srv.url, "model": "m", "api_key": "secret-key", "max_retries": 3, "auth_header": "api-key", "auth_scheme": ""})
            with self.assertRaises(LLMError) as cm:
                c.chat([{"role": "user", "content": "x"}])
            self.assertNotIn("secret-key", str(cm.exception))
            self.assertEqual(len(srv.requests), 1)  # 인증 오류는 다시 보내지 않는다
            self.assertEqual({k.lower(): v for k, v in srv.requests[0]["headers"].items()}["api-key"], "secret-key")  # 사내 게이트웨이식 헤더
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
