package com.human.mini_prj.rag.dto;

// [RAG 12장] Agent 의 item_lookup 도구에 돌려줄 상품 요약 (상세 설명은 120자까지만)
// status: ItemSellStatus 이름 그대로 ("SELL" / "SOLD_OUT"), FastAPI 가 "판매 중"/"품절"로 바꿔 LLM 에 보여 줌
// 엔티티(Item)를 그대로 내보내지 않고 필요한 필드만 담아 LLM 에 들어가는 정보와 토큰을 줄인다
public record ItemSummaryDto(Long itemId, String name, int price, int stock, String status, String detail) {
}
