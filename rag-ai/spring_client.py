import httpx

from settings import Settings

# FastAPI가 Spring의 내부 API(/internal/...)를 부를 때 쓰는 HTTP 클라이언트 클래스
# FastAPI SpringClient -> Spring /internal/keyword-search

class SpringClient:
    def __init__(self, settings: Settings):
        self.client = httpx.Client(
            base_url = settings.spring_base_url,
            headers={"X-Service-Token": settings.service_token},
            timeout=5.0,
        )

    def keyword_search(self, query: str, board_ids: list[int], limit: int) -> list[int]:
        """허용목록 안에서 키워드가 모두 들어 있는 글 번호 (관련도 순)."""
        if not board_ids:
            return []
        res = self.http.post("/internal/keyword-search",
                             json={"query": query, "boardIds": board_ids, "limit": limit})
        res.raise_for_status()
        return res.json()

    def items(self, keyword: str) -> list[dict]:
        """[12장] 상품명에 키워드가 들어간 상품."""
        res = self.http.get("/internal/items", params={"keyword": keyword})
        res.raise_for_status()
        return res.json()

    def close(self):
        self.http.close()
