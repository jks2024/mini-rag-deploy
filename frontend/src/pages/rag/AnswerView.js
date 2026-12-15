import styled from "styled-components";

// 답변 + 출처 + LangGraph 실행 경로(trace)
// 목표: 서버가 준 JSON 을 사람이 "검증할 수 있는" 화면으로 바꾸기

const NODE_LABEL = {
  retrieve: "검색",
  grade: "근거 평가",
  rewrite: "질문 재작성",
  generate: "답변 생성",
  abstain: "답변 보류",
  format: "정리",
  // [12장] Agent: "판단"은 LLM 이 다음 행동을 고른 단계, "tool:이름"은 우리 서버가 실행한 도구
  agent: "판단(Agent)",
  "tool:board_search": "게시판 검색",
  "tool:today": "오늘 날짜",
  "tool:item_lookup": "상품 조회",
};

const NODE_COLOR = {
  rewrite: ["var(--info-bg)", "var(--info-fg)"],
  generate: ["var(--ok-bg)", "var(--ok-fg)"],
  abstain: ["var(--warn-bg)", "var(--warn-fg)"],
  agent: ["var(--violet-bg)", "var(--violet-fg)"], // [12장] 판단(Agent) 은 보라
};
// [12장] 도구 호출(tool:*)은 청록. NODE_COLOR 에 없는 새 도구도 자동으로 청록으로 표시
const TOOL_COLOR = ["var(--teal-bg)", "var(--teal-fg)"];
const colorOf = (node) =>
  NODE_COLOR[node] ??
  (node.startsWith("tool:") ? TOOL_COLOR : ["var(--neutral-bg)", "var(--text)"]);

// [11장] 이 글을 찾은 검색
const VIA_LABEL = { keyword: "키워드", vector: "의미" };
const Via = styled.span`
  margin-left: 4px;
  padding: 0 6px;
  border-radius: 99px;
  font-size: 11px;
  font-weight: 700;
  /* 9차시 테마 변수: 다크 모드에서도 읽힘 */
  background: ${(p) => (p.$via === "keyword" ? "var(--warn-bg)" : "var(--accent-soft)")};
  color: ${(p) => (p.$via === "keyword" ? "var(--warn-fg)" : "var(--accent)")};
`;

const Box = styled.div`
  background: var(--surface);
  border-radius: 12px;
  padding: 16px 20px;
  box-shadow: 0 1px 4px var(--shadow);
  border-left: 5px solid ${(p) => (p.$abstained ? "#f97316" : "var(--accent)")};
`;
const Question = styled.p`
  margin: 0 0 8px;
  color: var(--text-2);
  font-size: 14px;
`;
const Answer = styled.p`
  margin: 0 0 12px;
  line-height: 1.6;
`;
const Cite = styled.button`
  border: none;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
  border-radius: 4px;
  padding: 0 4px;
  margin: 0 2px;
  cursor: pointer;
`;
const Heading = styled.h4`
  margin: 12px 0 6px;
  font-size: 14px;
  color: var(--text);
`;
const SourceList = styled.ol`
  margin: 0;
  padding-left: 20px;
  font-size: 14px;
  li {
    margin-bottom: 6px;
  }
`;
const LinkBtn = styled.button`
  border: none;
  background: none;
  padding: 0;
  color: var(--link);
  cursor: pointer;
  font-size: 14px;
`;
const Meta = styled.span`
  color: var(--text-3);
  font-size: 12px;
`;
const Snippet = styled.p`
  margin: 2px 0 0;
  color: var(--text-2);
  font-size: 13px;
`;
const TraceRow = styled.div`
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
  font-size: 12px;
`;
const Node = styled.span`
  padding: 2px 8px;
  border-radius: 99px;
  font-weight: 600;
  background: ${(p) => colorOf(p.$node)[0]};
  color: ${(p) => colorOf(p.$node)[1]};
`;

// 답변 속 [#3] 표시를 누르면 해당 게시글을 연다
const AnswerText = ({ text, onOpenBoard }) => {
  const parts = text.split(/(\[#\d+\])/g);
  return (
    <Answer>
      {parts.map((part, i) => {
        const m = part.match(/^\[#(\d+)\]$/);
        return m ? (
          <Cite key={i} type="button" onClick={() => onOpenBoard(Number(m[1]))}>
            {part}
          </Cite>
        ) : (
          <span key={i}>{part}</span>
        );
      })}
    </Answer>
  );
};

const AnswerView = ({ question, result, onOpenBoard }) => {
  const { answer, abstained, sources = [], trace = [] } = result;

  return (
    <Box $abstained={abstained}>
      <Question>Q. {question}</Question>
      <AnswerText text={answer} onOpenBoard={onOpenBoard} />

      {sources.length > 0 && (
        <>
          <Heading>출처 게시글</Heading>
          <SourceList>
            {sources.map((s) => (
              <li key={s.boardId}>
                <LinkBtn type="button" onClick={() => onOpenBoard(s.boardId)}>
                  #{s.boardId} {s.title}
                </LinkBtn>
                <Meta>
                  {" "}
                  · {s.author} · 유사도 {s.score.toFixed(2)}
                </Meta>
                {(s.via ?? []).map((v) => (
                  <Via key={v} $via={v}>
                    {VIA_LABEL[v] ?? v}
                  </Via>
                ))}
                {s.page > 0 && ` · 📎 ${s.fileName} ${s.page}쪽`}
                <Snippet>{s.snippet}</Snippet>
              </li>
            ))}
          </SourceList>
        </>
      )}

      <Heading>실행 경로 (LangGraph trace)</Heading>
      <TraceRow>
        {trace.map((node, i) => (
          <span key={i}>
            {i > 0 && (
              <span style={{ color: "var(--text-3)", marginRight: 4 }}>→</span>
            )}
            <Node $node={node} title={node}>
              {NODE_LABEL[node] ?? node}
            </Node>
          </span>
        ))}
      </TraceRow>
    </Box>
  );
};

export default AnswerView;
