package com.human.mini_prj.rag.dto;

import java.util.List;

public record KeywordSearchReqDto(String query, List<Long> boardIds, int limit) {
}
