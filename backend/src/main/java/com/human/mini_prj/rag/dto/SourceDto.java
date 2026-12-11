package com.human.mini_prj.rag.dto;

import java.util.List;   // ← 추가

// 답변의 근거가 된 게시글
// boardId: 원본 게시글 ID
// snippet: 실제로 검색된 청크
// score: 질문과 청크의 유사도 점수
public record SourceDto(Long boardId, String title, String author, String snippet,
                        double score, int page, String fileName,   // 10차시 첨부 PDF
                        List<String> via) {                        // [11장] 이 글을 찾은 검색
}