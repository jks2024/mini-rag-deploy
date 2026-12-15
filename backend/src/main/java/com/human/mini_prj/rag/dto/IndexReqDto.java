package com.human.mini_prj.rag.dto;

import java.time.LocalDateTime;

// record는 불변 데이터 전달 객체
// 모든 필드는 자동으로 private final
// 생성자, 접근메서드 등등이 자동으로 생성 됨, 보일러 플레이트 방지
// Spring -> Fast API 색인 요청
// [12장] regDate: 게시글 작성일. Agent 가 "오늘 모임 있어?" 같은 질문에서
//        today 도구의 오늘 날짜와 비교할 수 있도록 근거(청크)에 함께 저장한다.
//        Jackson 이 ISO-8601 문자열(예: 2026-11-26T10:05:00)로 보내고, FastAPI 는 reg_date(str)로 받는다.
//        /index 와 /index/file(meta JSON) 둘 다 이 DTO 를 그대로 직렬화하므로 한 곳만 고치면 된다.
public record IndexReqDto(Long boardId, String title, String content, String author, String email, LocalDateTime regDate) {
}
