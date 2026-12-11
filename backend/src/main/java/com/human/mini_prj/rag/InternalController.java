// rag/InternalController.java (새 파일) — items() 는 12차시에서 씁니다
package com.human.mini_prj.rag;

import com.human.mini_prj.exception.CustomException;
import com.human.mini_prj.rag.dto.ItemSummaryDto;
import com.human.mini_prj.rag.dto.KeywordSearchReqDto;
import com.human.mini_prj.repository.BoardRepository;
import com.human.mini_prj.repository.ItemRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.List;

// FastAPI(AI 서비스)만 부르는 내부 API. JWT 대신 X-Service-Token 으로 확인
// 브라우저(React)는 이 주소를 부르지 않음
@RestController
@RequestMapping("/internal")
@RequiredArgsConstructor
public class InternalController {
    private final RagProperties ragProperties;
    private final BoardRepository boardRepository;
    private final ItemRepository itemRepository;

    // [11장] 하이브리드 검색의 "키워드" 쪽: 허용목록(boardIds) 안의 READY 글만 찾음
    @PostMapping("/keyword-search")
    public List<Long> keywordSearch(@RequestHeader(value = "X-Service-Token", required = false) String token,
                                    @RequestBody KeywordSearchReqDto req) {
        checkToken(token);
        String booleanQuery = KeywordQuery.toBooleanQuery(req.query());
        if (booleanQuery.isEmpty() || req.boardIds() == null || req.boardIds().isEmpty()) {
            return List.of();
        }
        int limit = Math.max(1, Math.min(req.limit(), 10));
        return boardRepository.searchKeywordIds(booleanQuery, req.boardIds(), limit);
    }

    // [12장] Agent 의 item_lookup 도구: 상품명에 키워드가 들어간 상품 최대 5개
    @GetMapping("/items")
    public List<ItemSummaryDto> items(@RequestHeader(value = "X-Service-Token", required = false) String token,
                                      @RequestParam String keyword) {
        checkToken(token);
        return itemRepository.findByItemNmContaining(keyword.strip()).stream()
                .limit(5)
                .map(i -> new ItemSummaryDto(i.getId(), i.getItemNm(), i.getPrice(), i.getStockNumber(),
                        i.getItemSellStatus() == null ? null : i.getItemSellStatus().name(),
                        i.getItemDetail() == null ? "" : i.getItemDetail().substring(0, Math.min(120, i.getItemDetail().length()))))
                .toList();
    }

    // 시간 차 공격을 막기 위해 MessageDigest.isEqual 로 비교 (FastAPI 의 secrets.compare_digest 와 같은 역할)
    private void checkToken(String token) {
        String expected = ragProperties.serviceToken();
        if (token == null || expected == null
                || !MessageDigest.isEqual(token.getBytes(StandardCharsets.UTF_8), expected.getBytes(StandardCharsets.UTF_8))) {
            throw new CustomException(HttpStatus.UNAUTHORIZED, "INVALID_SERVICE_TOKEN", "서비스 토큰이 올바르지 않습니다.");
        }
    }
}