"""[12장] AI Agent: LLM 이 질문을 보고 도구를 골라 쓰고, 결과를 보고 다시 판단한다.

고정 RAG(graph.py)는 항상 retrieve → grade → generate 순서로만 움직인다.
Agent 는 agent ⇄ tools 루프를 돈다 (ReAct: 생각 → 행동(도구) → 관찰(결과) → 다시 생각).
  agent : LLM 이 "어떤 도구를 어떤 입력으로 부를지" 또는 "이제 답할지"를 정함
  tools : LLM 이 고른 도구를 우리 코드가 실제로 실행하고 결과를 대화에 붙임

핵심: LLM 은 도구를 실행하지 않는다. tool_calls(이름 + 인자) 요청만 돌려주고,
      실행·DB 조회는 이 파일의 코드가 한 뒤 ToolMessage 로 결과를 다시 보낸다.

안전 원칙 (교안 개념 ④)
  1) 도구도 권한 안에서만 : 허용목록(board_ids)은 클로저로 묶어 둠. LLM 이 고르는 인자는 검색어뿐
  2) DB 는 Spring 을 거쳐서 : 상품도 /internal/items (서비스 토큰). FastAPI 가 MySQL 에 직접 붙지 않음
  3) 무한 루프 막기        : max_steps 번 agent 를 돌면 도구 요청이 있어도 멈춤
  4) 도구 실패도 결과로    : 예외 대신 "도구 실행 실패" ToolMessage → LLM 이 알고 다음 판단
  5) 보류 판단은 코드가    : 게시글·상품 근거를 하나도 못 찾았으면 abstained=true (LLM 의 말만 믿지 않음)
"""
import operator
from datetime import datetime
from typing import Annotated, TypedDict
from zoneinfo import ZoneInfo

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from engine import ABSTAIN_MESSAGE, body_of, format_context
from hybrid import hybrid_search, is_evidence
from settings import Settings

# 시스템 프롬프트 = Agent 의 행동 규칙. 도구 docstring 과 함께 "언제 어떤 도구를 쓸지"를 정하는 근거가 됨
SYSTEM = """너는 커뮤니티 게시판과 쇼핑몰의 AI 도우미다. 답하기 전에 도구로 근거를 찾는다.
- 게시판 내용(공지, 일정, 과제, 오류 해결법 등)은 board_search 로 찾는다. 질문에 물어보는 것이 여러 가지면 나눠서 여러 번 찾는다.
- '오늘', '내일', '이번 주' 같은 날짜 표현이 있으면 today 로 오늘 날짜를 확인하고, 게시글의 작성일과 비교해서 답한다.
- 상품의 가격·재고·판매 상태는 item_lookup 으로 찾는다. 게시판 글로 추측하지 않는다.
- 도구 결과에 없는 내용은 추측하지 말고 '찾지 못했습니다'라고 말한다.
- 게시판 근거로 쓴 문장 끝에는 [#글번호]를 붙인다.
- 한국어로 4문장 이내로 답한다."""

WEEKDAYS = "월화수목금토일"          # datetime.weekday(): 월요일=0 … 일요일=6
SELL_STATUS = {"SELL": "판매 중", "SOLD_OUT": "품절"}   # Spring ItemSellStatus → 화면 문구


class AgentState(TypedDict):
    # add_messages 리듀서: 노드가 돌려준 메시지를 대화 뒤에 "쌓음"(덮어쓰지 않음). 4차시 trace 의 operator.add 와 같은 원리
    messages: Annotated[list[AnyMessage], add_messages]  # 대화: 질문 → (도구 호출 → 도구 결과)* → 답변
    trace: Annotated[list[str], operator.add]            # 화면에 보여 줄 실행 경로 (agent, tool:이름 …)
    steps: int                                           # agent 노드를 몇 번 돌았는지 (무한 루프 방지)


class Agent:
    def __init__(self, engine, settings: Settings, spring, llm=None, max_steps: int | None = None):
        self.engine = engine
        self.settings = settings
        self.spring = spring
        self.max_steps = max_steps or settings.agent_max_steps
        if llm is None:   # 테스트에서는 가짜 LLM 을 넣어 OpenAI 없이 그래프를 검증함 (tests/test_agent.py)
            from langchain_openai import ChatOpenAI
            if not settings.openai_api_key:
                # Agent 는 LLM 이 도구를 골라야 하므로 스텁으로 대신할 수 없음 → 서버 시작 시 바로 알림
                raise RuntimeError("RAG_MODE=agent 에는 OPENAI_API_KEY 가 필요합니다.")
            llm = ChatOpenAI(model=settings.openai_chat_model, temperature=0, api_key=settings.openai_api_key)
        self.llm = llm

    # 도구는 요청마다 만든다: 이 사용자의 허용목록(board_ids) 안에서만 검색하도록 묶어 두기 위해
    # found: 도구가 찾은 근거를 모으는 그릇 (출처 목록 + 근거 유무). 요청마다 새로 만들어 사용자끼리 섞이지 않음
    def _tools(self, board_ids: list[int], top_k: int, found: dict):
        engine, spring, settings = self.engine, self.spring, self.settings

        # @tool: 함수 이름·docstring·타입 힌트가 그대로 LLM 에게 가는 "도구 설명서(JSON 스키마)"가 됨
        @tool
        def board_search(query: str) -> str:
            """게시판 글을 검색한다. query 는 찾을 내용을 짧게 쓴 검색어(예: '스터디 모임 시간')."""
            # 11차시 하이브리드 검색을 그대로 재사용. board_ids 는 LLM 이 아니라 클로저에서 옴
            chunks = hybrid_search(engine, spring, query, board_ids, top_k, settings.rrf_k)
            kept = [c for c in chunks if is_evidence(c, engine.min_score)]
            if not kept:
                return "관련 게시글을 찾지 못했습니다."
            found["evidence"] = True
            for c in kept:  # 출처: 글마다 점수가 가장 높은 청크 하나 (여러 번 검색해도 글 단위로 합침)
                old = found["sources"].get(c.board_id)
                if old is None or c.score > old["score"]:
                    found["sources"][c.board_id] = {
                        "board_id": c.board_id, "title": c.title, "author": c.author,
                        "snippet": body_of(c.text)[:120], "score": c.score, "via": list(c.via),
                        "page": c.page, "file_name": c.file_name}   # 10차시 첨부 PDF 쪽
            return format_context(kept)   # LLM 에게는 작성일·첨부 쪽까지 포함된 근거 텍스트를 돌려줌

        @tool
        def today() -> str:
            """오늘 날짜, 요일, 현재 시각 (한국 시간)."""
            # LLM 은 오늘 날짜를 모른다 → 서버 시계로 알려 줌. 서버 TZ 와 상관없이 항상 Asia/Seoul
            now = datetime.now(ZoneInfo("Asia/Seoul"))
            return f"{now:%Y-%m-%d} ({WEEKDAYS[now.weekday()]}요일) {now:%H:%M}"

        @tool
        def item_lookup(keyword: str) -> str:
            """상품명으로 상품의 가격, 재고, 판매 상태를 찾는다. keyword 는 상품명의 일부(예: '노트북')."""
            items = spring.items(keyword)   # Spring /internal/items (서비스 토큰) → MySQL item 테이블
            if not items:
                return f"'{keyword}' 상품을 찾지 못했습니다."
            found["evidence"] = True        # 상품도 근거로 인정 (출처 목록은 게시글만 표시)
            return "\n".join(
                f"- {i['name']}: {i['price']:,}원, 재고 {i['stock']}개, "
                f"{SELL_STATUS.get(i.get('status'), '판매 상태 미정')} ({i.get('detail') or ''})"
                for i in items)

        return [board_search, today, item_lookup]

    def run(self, question: str, board_ids: list[int], top_k: int) -> dict:
        found = {"sources": {}, "evidence": False}
        tools = self._tools(board_ids, top_k, found)
        tools_by_name = {t.name: t for t in tools}
        llm = self.llm.bind_tools(tools)   # LLM 에게 "이런 도구들을 쓸 수 있다"고 알려 줌 (이름·설명·입력 형식)

        # ① agent: 질문과 지금까지의 도구 결과를 보고, 도구를 더 부를지 답할지 결정
        def agent(state: AgentState) -> dict:
            response = llm.invoke([SystemMessage(SYSTEM)] + state["messages"])   # SystemMessage 는 상태에 쌓지 않고 매번 앞에 붙임
            return {"messages": [response], "trace": ["agent"], "steps": state["steps"] + 1}

        # ② tools: LLM 이 요청한 도구 호출(tool_calls)을 하나씩 실행해 결과를 ToolMessage 로 돌려줌
        #    LangGraph 의 ToolNode 가 하는 일과 같음. 동작을 보여 주려고 직접 씀
        def call_tools(state: AgentState) -> dict:
            results, trace = [], []
            for call in state["messages"][-1].tool_calls:
                fn = tools_by_name.get(call["name"])
                try:
                    output = fn.invoke(call["args"]) if fn else f"없는 도구입니다: {call['name']}"
                except Exception as e:  # 도구가 실패해도 Agent 가 알고 다음 판단을 하도록 결과로 돌려줌
                    output = f"도구 실행 실패: {type(e).__name__}"
                # tool_call_id: 어느 요청에 대한 결과인지 짝을 맞춤. 하나라도 빠지면 OpenAI 가 400 오류
                results.append(ToolMessage(content=str(output), tool_call_id=call["id"]))
                trace.append(f"tool:{call['name']}")
            return {"messages": results, "trace": trace}

        # ③ 분기: 도구 호출이 있으면 tools 로, 없으면(= 답변) 끝. 상한(max_steps)에 닿아도 끝
        def route(state: AgentState) -> str:
            last = state["messages"][-1]
            if getattr(last, "tool_calls", None) and state["steps"] < self.max_steps:
                return "tools"
            return END

        g = StateGraph(AgentState)
        g.add_node("agent", agent)
        g.add_node("tools", call_tools)
        g.add_edge(START, "agent")
        g.add_conditional_edges("agent", route, {"tools": "tools", END: END})
        g.add_edge("tools", "agent")   # ← 루프: 도구 결과를 보고 다시 판단
        graph = g.compile()

        # recursion_limit: LangGraph 의 기본 상한(25 단계). agent+tools 2단계 × max_steps 보다 여유 있게
        result = graph.invoke({"messages": [HumanMessage(question)], "trace": [], "steps": 0},
                              config={"recursion_limit": self.max_steps * 2 + 5})
        # 상한에 걸려 마지막 메시지가 tool_calls 뿐이면 content 가 비어 있음 → 보류 문구 (교안 '더 해 볼 것' 참고)
        answer = result["messages"][-1].content or ABSTAIN_MESSAGE
        sources = sorted(found["sources"].values(), key=lambda s: s["score"], reverse=True)
        return {   # 응답 형식은 고정 RAG(run_graph)와 같음 → Spring·React 는 거의 그대로
            "answer": answer,
            "abstained": not found["evidence"],   # 게시글·상품 근거를 하나도 못 찾았으면 보류로 표시 (주황 테두리)
            "sources": sources,
            "trace": result["trace"],
        }


def build_agent(engine, settings: Settings, spring) -> Agent:
    return Agent(engine, settings, spring)
