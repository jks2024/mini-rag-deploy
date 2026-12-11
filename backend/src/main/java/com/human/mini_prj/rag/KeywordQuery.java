package com.human.mini_prj.rag;

import java.util.Arrays;
import java.util.Set;
import java.util.stream.Collectors;

public final class KeywordQuery {
    // 검색에 도움이 안되는 질문 표현
    private static final Set<String> STOP = Set.of(
            "언제", "어디", "어떻게", "무엇", "뭐야", "있어", "있나요", "하나요", "인가요",
            "되나요", "할까요", "알려줘", "궁금해", "어때", "그리고", "관련");

    private KeywordQuery() {}

    public static String toBooleanQuery(String question) {
        if (question == null) return "";
        return Arrays.stream(question.split("\\s+"))
                .map(t -> t.replaceAll("[^0-9A-Za-z가-힣]", ""))   // 물음표·따옴표 등 제거 (BOOLEAN 연산자 주입 방지)
                .filter(t -> t.length() >= 2 && !STOP.contains(t)) // ngram 은 2글자 단위라 1글자는 못 찾음
                .distinct()
                .limit(5)
                .map(t -> "+\"" + t + "\"")                          // + : 반드시 포함, "..." : 붙어 있는 그대로
                .collect(Collectors.joining(" "));
    }
}
