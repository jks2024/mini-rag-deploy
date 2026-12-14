"""[11장] 하이브리드 검색: 키워드(MySQL FULLTEXT) + 의미(벡터 유사도)를 RRF 로 합친다."""
import logging
from dataclasses import replace

from engine import Chunk, bigrams

log = logging.getLogger("rag")


def best_chunk(chunks: list[Chunk], query: str) -> Chunk:
    """키워드로만 찾은 글: 여러 청크 중 질문과 글자가 가장 많이 겹치는 청크를 근거로 (첫 청크 고정 X)."""
    q = bigrams(query)
    return max(chunks, key=lambda c: len(q & bigrams(c.text)))


def hybrid_search(engine, spring, query: str, board_ids: list[int], k: int, rrf_k: int = 60) -> list[Chunk]:
    # ① 의미 검색: 청크 단위 결과 → 글 단위 순위
    #    같은 글의 청크가 여러 개 걸려도 가장 좋은 순위 1번만 (안 그러면 청크가 많은 글의 RRF 점수가 부풀려짐)
    vector_rank: dict[int, int] = {}
    best: dict[int, Chunk] = {}
    for c in engine.search(query, board_ids, k):          # 점수 내림차순
        if c.board_id not in best:
            vector_rank[c.board_id] = len(vector_rank) + 1
            best[c.board_id] = c

    # ② 키워드 검색: Spring 이 MySQL 에서 찾은 글 번호 순위 (실패해도 의미 검색만으로 계속)
    try:
        keyword_ids = spring.keyword_search(query, board_ids, k) if spring else []
    except Exception as e:
        log.warning("[hybrid] 키워드 검색 실패, 벡터 검색만 사용: %s", e)
        keyword_ids = []
    keyword_rank = {b: r for r, b in enumerate(keyword_ids, start=1)}

    # 벡터에는 안 나온 글: 그 글의 청크 중 질문과 가장 맞는 청크를 가져옴 (벡터 점수는 0.0)
    by_board: dict[int, list[Chunk]] = {}
    for c in engine.chunks_of([b for b in keyword_ids if b not in best]):
        by_board.setdefault(c.board_id, []).append(c)
    for b, cs in by_board.items():
        best[b] = best_chunk(cs, query)

    # ③ RRF(Reciprocal Rank Fusion): 점수 대신 "순위"로 합친다. 각 목록에서 1/(rrf_k + 순위) 를 더함
    def rrf(b: int) -> float:
        s = 0.0
        if b in vector_rank:
            s += 1 / (rrf_k + vector_rank[b])
        if b in keyword_rank:
            s += 1 / (rrf_k + keyword_rank[b])
        return s

    ranked = sorted(best, key=rrf, reverse=True)[:k]
    log.info("[hybrid] query=%s vector=%s keyword=%s → %s", query,
             [(b, best[b].score) for b in vector_rank], keyword_ids, ranked)
    out = []
    for b in ranked:
        c = best[b]
        via = tuple(v for v, ranks in (("keyword", keyword_rank), ("vector", vector_rank)) if b in ranks)
        out.append(replace(c, via=via))   # page·file_name·reg_date 는 그대로, via 만 채움 (원본 청크는 건드리지 않음)
    return out


def is_evidence(chunk: Chunk, min_score: float) -> bool:
    """근거로 인정: 키워드가 모두 들어 있거나(정확한 일치), 의미가 충분히 가깝거나."""
    return "keyword" in chunk.via or chunk.score >= min_score
