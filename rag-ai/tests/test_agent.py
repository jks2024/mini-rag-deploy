"""[12장] Agent 그래프 테스트 — OpenAI 없이 "정해진 순서로 도구를 부르는 가짜 LLM"으로 검증
실행: rag-ai 폴더에서  pytest -v tests/test_agent.py

실제 LLM 은 매번 경로가 조금씩 다르므로, 여기서는 LLM 판단 대신 그래프의 "배관"을 확인한다.
  - tool_calls → 도구 실행 → ToolMessage(tool_call_id 짝) → 다시 agent 로 돌아오는 루프
  - 허용목록·근거 없음(보류)·max_steps·도구 실패 처리 같은 안전 원칙
"""
import os

os.environ.setdefault("SERVICE_TOKEN", "test-token")
os.environ["RAG_ENGINE"] = "stub"
os.environ["STUB_MIN_SCORE"] = "0.3"
os.environ["RAG_MODE"] = "rag"          # API 테스트는 고정 RAG 모드로 (Agent 는 OpenAI 키가 필요)

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from agent import Agent
from app import app
from engine import ABSTAIN_MESSAGE, Chunk, StubEngine, format_context
from settings import Settings

HEADERS = {"X-Service-Token": os.environ["SERVICE_TOKEN"]}


class FakeLLM:
    """bind_tools/invoke 만 흉내 내는 가짜 채팅 모델. script 의 AIMessage 를 차례로 돌려줌."""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []            # agent 노드가 LLM 에 보낸 메시지 목록 (호출마다)
        self.bound = []

    def bind_tools(self, tools):
        self.bound = [t.name for t in tools]
        return self

    def invoke(self, messages):
        self.seen.append(list(messages))
        msg = self.script.pop(0) if len(self.script) > 1 else self.script[0]   # 마지막 응답은 계속 반복
        # 매번 새 메시지로 복사: 같은 객체(같은 id)를 돌려주면 add_messages 가 "같은 메시지 수정"으로 보고
        # 대화 뒤에 쌓지 않고 덮어씀 (실제 LLM 은 호출마다 새 id 의 메시지를 돌려줌)
        return msg.model_copy(update={"id": None})


class FakeSpring:
    """Spring 내부 API 대역: 키워드 검색은 결과 없음, 상품은 교안 data.sql 의 3개."""
    ITEMS = [
        {"itemId": 1, "name": "노트북 15인치", "price": 1290000, "stock": 5, "status": "SELL", "detail": "16GB"},
        {"itemId": 3, "name": "기계식 키보드", "price": 89000, "stock": 0, "status": "SOLD_OUT", "detail": "적축"},
    ]

    def __init__(self, fail_items=False):
        self.fail_items = fail_items

    def keyword_search(self, query, board_ids, limit):
        return []

    def items(self, keyword):
        if self.fail_items:
            raise ConnectionError("spring down")
        return [i for i in self.ITEMS if keyword in i["name"]]


def call(name, args=None, cid=None):
    return {"name": name, "args": args or {}, "id": cid or f"call_{name}", "type": "tool_call"}


@pytest.fixture
def engine():
    e = StubEngine(Settings())
    e.index(1, "스터디 모임 안내", "파이썬 스터디는 매주 목요일 저녁 7시에 모입니다.", "홍길동", "a@a.com",
            reg_date="2026-11-25T10:05:00")
    e.index(2, "과제 마감 안내", "미니 프로젝트 과제 마감은 11월 26일 자정입니다.", "홍길동", "a@a.com",
            reg_date="2026-11-24T09:00:00")
    return e


def make_agent(engine, script, spring=None, max_steps=6):
    llm = FakeLLM(script)
    return Agent(engine, Settings(), spring or FakeSpring(), llm=llm, max_steps=max_steps), llm


def test_parallel_tools_then_item_lookup(engine):
    """교안 예시: today·board_search 동시 호출 → item_lookup → 답변 (3번 판단)"""
    agent, llm = make_agent(engine, [
        AIMessage("", tool_calls=[call("today"), call("board_search", {"query": "스터디 모임"})]),
        AIMessage("", tool_calls=[call("item_lookup", {"keyword": "노트북"})]),
        AIMessage("스터디는 목요일 저녁 7시입니다 [#1]. 노트북은 재고 5개입니다."),
    ])
    r = agent.run("오늘 스터디 있고 노트북 재고 있어?", [1, 2], 4)

    assert llm.bound == ["board_search", "today", "item_lookup"]           # bind_tools 로 도구 3개 연결
    assert r["trace"] == ["agent", "tool:today", "tool:board_search", "agent", "tool:item_lookup", "agent"]
    assert r["abstained"] is False
    assert r["answer"].startswith("스터디는")
    assert r["sources"][0]["board_id"] == 1 and r["sources"][0]["via"] == ["vector"]

    # 2번째 판단 때 LLM 이 받은 메시지: System, Human, AI, Tool, Tool (교안 표와 같음)
    second = llm.seen[1]
    assert [type(m).__name__ for m in second] == ["SystemMessage", "HumanMessage", "AIMessage", "ToolMessage", "ToolMessage"]
    tool_msgs = [m for m in second if isinstance(m, ToolMessage)]
    assert [m.tool_call_id for m in tool_msgs] == ["call_today", "call_board_search"]   # 요청-결과 짝
    assert "작성일: 2026-11-25" in tool_msgs[1].content                                  # 근거에 작성일
    assert "요일)" in tool_msgs[0].content                                               # today 형식

    third = llm.seen[2]
    assert "1,290,000원, 재고 5개, 판매 중" in third[-1].content


def test_two_board_searches_merge_sources(engine):
    """질문이 두 가지면 board_search 를 두 번 → 출처에 두 글 모두"""
    agent, _ = make_agent(engine, [
        AIMessage("", tool_calls=[call("board_search", {"query": "스터디 모임 시간"}, "c1"),
                                  call("board_search", {"query": "과제 마감"}, "c2")]),
        AIMessage("목요일 7시 [#1], 마감은 11월 26일 [#2]"),
    ])
    r = agent.run("스터디 언제고, 과제 마감은 언제야?", [1, 2], 4)
    assert {s["board_id"] for s in r["sources"]} == {1, 2}
    assert r["trace"].count("tool:board_search") == 2


def test_sold_out_item(engine):
    agent, llm = make_agent(engine, [
        AIMessage("", tool_calls=[call("item_lookup", {"keyword": "키보드"})]),
        AIMessage("기계식 키보드는 품절입니다."),
    ])
    r = agent.run("키보드 살 수 있어?", [1, 2], 4)
    assert "재고 0개, 품절" in llm.seen[1][-1].content
    assert r["abstained"] is False and r["sources"] == []   # 상품은 근거로 인정, 출처 목록은 게시글만


def test_no_evidence_abstains(engine):
    """근거를 하나도 못 찾으면 LLM 답변과 상관없이 코드가 abstained=true"""
    agent, _ = make_agent(engine, [
        AIMessage("", tool_calls=[call("board_search", {"query": "오늘 날씨"})]),
        AIMessage("날씨 정보는 찾지 못했습니다."),
    ])
    r = agent.run("오늘 날씨 어때?", [1, 2], 4)
    assert r["abstained"] is True and r["sources"] == []


def test_allowlist_bound_in_tool(engine):
    """허용목록이 [2] 이면 board_search 는 1번 글을 볼 수 없음 (LLM 은 검색어만 고름)"""
    agent, _ = make_agent(engine, [
        AIMessage("", tool_calls=[call("board_search", {"query": "파이썬 스터디 목요일 저녁"})]),
        AIMessage("찾지 못했습니다."),
    ])
    r = agent.run("스터디 언제?", [2], 4)
    assert all(s["board_id"] != 1 for s in r["sources"])


def test_max_steps_stops_loop(engine):
    """LLM 이 계속 도구를 불러도 max_steps 번 판단하면 멈춤 → 마지막 메시지에 글이 없어 보류 문구"""
    agent, llm = make_agent(engine, [AIMessage("", tool_calls=[call("today")])], max_steps=3)
    r = agent.run("계속 도구 불러", [1], 4)
    assert r["trace"].count("agent") == 3
    assert r["trace"][-1] == "agent"            # 3번째 판단 뒤 tools 로 가지 않음
    assert r["answer"] == ABSTAIN_MESSAGE
    assert len(llm.seen) == 3


def test_tool_failure_and_unknown_tool_become_results(engine):
    """도구 예외·없는 도구도 ToolMessage 로 돌려주고 그래프는 계속 진행"""
    agent, llm = make_agent(engine, [
        AIMessage("", tool_calls=[call("item_lookup", {"keyword": "노트북"}), call("weather", {"city": "천안"})]),
        AIMessage("상품 조회에 실패했습니다."),
    ], spring=FakeSpring(fail_items=True))
    r = agent.run("노트북 재고?", [1], 4)
    contents = [m.content for m in llm.seen[1] if isinstance(m, ToolMessage)]
    assert contents == ["도구 실행 실패: ConnectionError", "없는 도구입니다: weather"]
    assert r["trace"] == ["agent", "tool:item_lookup", "tool:weather", "agent"]
    assert r["abstained"] is True


def test_agent_requires_openai_key(engine):
    s = Settings(openai_api_key="")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        Agent(engine, s, FakeSpring())


# ───────── 작성일(reg_date) 이 색인 → 근거까지 이어지는지 ─────────
def test_format_context_keeps_attachment_label_and_date():
    c = Chunk(5, "강의계획서", "강사", "제목: 강의계획서\n본문", page=3, file_name="a.pdf", reg_date="2026-12-15T09:00:00")
    assert format_context([c]).startswith("[#5] 강의계획서 (첨부 a.pdf 3쪽) (작성자: 강사, 작성일: 2026-12-15)")
    no_date = Chunk(6, "공지", "강사", "본문")
    assert "작성일" not in format_context([no_date])


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_health_shows_mode(client):
    assert client.get("/health").json()["mode"] == "rag"


def test_index_api_accepts_reg_date_and_null(client):
    engine = client.app.state.engine
    r = client.post("/index", headers=HEADERS, json={
        "boardId": 20, "title": "오늘의 모임", "content": "천안역에서 오늘 7시에 모임", "author": "강사",
        "email": "t@a.com", "regDate": "2026-12-14T18:00:00"})
    assert r.status_code == 200
    assert engine.store[20][0].reg_date == "2026-12-14T18:00:00"
    # 고정 RAG 검색 결과에도 작성일이 따라옴 (search 의 replace 가 reg_date 유지)
    assert engine.search("천안역 모임", [20], 1)[0].reg_date == "2026-12-14T18:00:00"

    r = client.post("/index", headers=HEADERS, json={      # Spring 의 regTime 이 null 인 예전 글
        "boardId": 21, "title": "예전 글", "content": "내용", "author": "강사", "email": "t@a.com", "regDate": None})
    assert r.status_code == 200 and engine.store[21][0].reg_date == ""
    client.delete("/index/20", headers=HEADERS)
    client.delete("/index/21", headers=HEADERS)
