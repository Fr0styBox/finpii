import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from finpii import ChatLLM, LLMError, scan

DOC = "성명: 김민수, 연락처 010-1234-5678\n주문 123-456-789012\n별명은 달빛여우"


def test_hybrid_sends_only_masked_context_and_applies_verdicts():
    sent = []

    def llm(system, user):
        sent.append(user)
        return '```json\n[{"id": 0, "verdict": "not_personal"}]\n```'

    r = scan(DOC, mode="hybrid", llm=llm)
    assert "김민수" not in sent[0] and "010-1234" not in sent[0]
    assert "«123-456-789012»" in sent[0]
    assert not r.suspected and r.rejected[0].text == "123-456-789012"

    r = scan(DOC, mode="hybrid", llm=lambda s, u: '[{"id": 0, "verdict": "personal"}]')
    assert r.level == 1 and r.confirmed[-1].source == "rule+llm"


def boom(system, user):
    raise LLMError("연결 실패")


@pytest.mark.parametrize("llm", [boom, lambda s, u: "모르겠습니다", lambda s, u: "[1, 2]", lambda s, u: '[{"id": 9, "verdict": "not_personal"}]',
                                 lambda s, u: '[{"id": true, "verdict": "not_personal"}]', lambda s, u: '[{"id": 0, "verdict": ["x"]}]'])
def test_bad_llm_answers_keep_suspects(llm):
    r = scan(DOC, mode="hybrid", llm=llm)
    assert [e.text for e in r.suspected] == ["123-456-789012"]


def test_failure_is_reported():
    assert "could not be reviewed: 1" in scan(DOC, mode="hybrid", llm=boom).warnings[0]


def test_llm_mode_adds_missed_items_as_suspects():
    def llm(system, user):
        if user.startswith("["):
            return "[]"
        return '[{"type": "PERSON", "text": "달빛여우"}, {"type": "PERSON", "text": "문서에 없음"}, {"type": "없는유형", "text": "별명"}]'

    r = scan(DOC, mode="llm", llm=llm)
    new = [e for e in r.entities if e.source == "llm"]
    assert [(e.text, e.status.value, e.level) for e in new] == [("달빛여우", "suspected", 2)]


def test_llm_mode_covers_long_documents():
    text = "가나다 " * 2000 + "별명은 달빛여우"
    r = scan(text, mode="llm", llm=lambda s, u: '[{"type": "PERSON", "text": "달빛여우"}]' if "달빛여우" in u else "[]")
    assert [text[e.start:e.end] for e in r.entities if e.source == "llm"] == ["달빛여우"]


@pytest.mark.parametrize("url", ["https://api.openai.com/v1", "http://localhost.evil.com/v1", "http://10.0.0.5:8000/v1"])
def test_external_llm_needs_permission(url):
    with pytest.raises(ValueError, match="allow_external"):
        ChatLLM("m", url)
    ChatLLM("m", url, allow_external=True)


@pytest.fixture
def server():
    state = {"status": 200, "body": {"choices": [{"message": {"content": "[]"}}]}, "seen": []}

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            state["seen"].append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(state["status"])
            if state["status"] == 302:
                self.send_header("Location", "http://example.com/")
            self.end_headers()
            self.wfile.write(json.dumps(state["body"]).encode())

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{s.server_port}/v1"
    yield state
    s.shutdown()
    s.server_close()


def test_chat_client(server):
    assert ChatLLM("모델", server["url"], api_key="k")("sys", "user") == "[]"
    path, headers, body = server["seen"][0]
    assert path == "/v1/chat/completions" and headers["Authorization"] == "Bearer k"
    assert body["model"] == "모델" and [m["role"] for m in body["messages"]] == ["system", "user"]


@pytest.mark.parametrize("change", [{"status": 500}, {"status": 302}, {"body": {}}, {"body": {"choices": [{"message": {"content": None}}]}}])
def test_chat_client_errors(server, change):
    server.update(change)
    with pytest.raises(LLMError):
        ChatLLM("m", server["url"])("s", "u")


def test_model_is_chosen_by_name(monkeypatch):
    local = ChatLLM.choose("ollama/qwen3:8b")
    assert (local.model, local.url) == ("qwen3:8b", "http://localhost:11434/v1/chat/completions")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert ChatLLM.choose("openai/some-model", allow_external=True).url.startswith("https://api.openai.com/")
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        ChatLLM.choose("openai/some-model", allow_external=True)
    for bad in ("qwen3:8b", "ollama/", "없는서비스/모델"):
        with pytest.raises(ValueError, match="service"):
            ChatLLM.choose(bad)


@pytest.mark.parametrize("name", ["openai/x", "anthropic/x", "gemini/x"])
def test_named_external_model_still_needs_consent(name):
    with pytest.raises(ValueError, match="allow_external"):
        scan(DOC, mode="hybrid", llm=name)


def test_llm_cannot_remove_identity_numbers():
    r = scan("이걸로 해주세요 4854-6260-7806-6277", mode="hybrid", llm=lambda s, u: '[{"id": 0, "verdict": "not_personal"}]')
    assert [e.type for e in r.suspected] == ["CARD"] and "남김" in r.suspected[0].reason


def test_implausible_answers_are_dropped():
    answer = json.dumps([{"type": "PERSON", "text": t} for t in (".", "저", "회사", "2만원", "달빛여우")], ensure_ascii=False)
    r = scan("저 회사 달빛여우 2만원.", mode="llm", llm=lambda s, u: answer)
    assert [e.text for e in r.entities if e.source == "llm"] == ["달빛여우"]


@pytest.mark.parametrize("answer", ['<think>[1] 고민 중</think>[{"type": "PERSON", "text": "달빛여우"}]',
                                    '[{"type": "PERSON", "text": "달빛여우"}, {"type": "PERS'])
def test_thinking_and_cut_off_answers_are_read(answer):
    r = scan("별명은 달빛여우", mode="llm", llm=lambda s, u: answer)
    assert [e.text for e in r.entities if e.source == "llm"] == ["달빛여우"]


def test_the_model_is_not_asked_for_personal_details_such_as_gender():
    asked = []

    def llm(system, user):
        asked.append(system)
        return '[{"type": "GENDER", "text": "여우"}, {"type": "LOCATION", "text": "달빛"}]'

    r = scan("별명은 달빛 여우입니다", mode="llm", llm=llm)
    assert "PERSON" in asked[-1] and "GENDER" not in asked[-1] and "LOCATION" not in asked[-1]
    assert not r.entities
