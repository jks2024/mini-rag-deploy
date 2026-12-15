import re
from dataclasses import dataclass, replace
from langchain_core.output_parsers import StrOutputParser  # LLM이 반환한 메시지 객체에서 답변 텍스트만 추출
from langchain_core.prompts import ChatPromptTemplate      # LLM에게 전달할 질문과 지시문을 정해진 형식으로 구성
from langchain_text_splitters import RecursiveCharacterTextSplitter
from settings import Settings
from datetime import datetime, timezone

@dataclass
class Chunk:
    board_id: int
    title: str
    author: str
    text: str
    score: float = 0.0          # 벡터 유사도 (키워드로만 찾은 글은 0.0)
    page: int = 0               # [10장] 첨부 PDF 쪽 번호 (본문 청크는 0)
    file_name: str = ""         # [10장] 첨부 파일 이름
    reg_date: str = ""          # [12장] 작성일
    via: tuple = ()             # [11장] 찾은 검색: ("keyword",), ("vector",), ("keyword", "vector")

# ───────────────────────── 공통 도우미 ─────────────────────────
def make_splitter(settings: Settings) -> RecursiveCharacterTextSplitter:
    # \n\n → \n → ". " → 공백 순서로 자연스러운 경계를 찾아 자름
    return RecursiveCharacterTextSplitter(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )


def chunk_texts(splitter: RecursiveCharacterTextSplitter, title: str, content: str) -> list[str]:
    """청크마다 제목을 붙여 둡니다. 본문만 있는 청크도 어떤 글인지 검색될 수 있게 하기 위함."""
    pieces = splitter.split_text(content) if content.strip() else []
    if not pieces:
        pieces = [""]
    return [f"제목: {title}\n{p}".strip() for p in pieces]

# chunk_texts() 아래에 추가
def chunk_pages(splitter: RecursiveCharacterTextSplitter, title: str, file_name: str,
                pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """[10장] 첨부 PDF 를 쪽마다 나눠 청크로. 쪽 번호를 지키려고 쪽을 넘겨 합치지 않음."""
    out = []
    for page, text in pages:
        for piece in splitter.split_text(text):
            out.append((page, f"제목: {title} (첨부 {file_name} {page}쪽)\n{piece}"))
    return out


def all_chunks(splitter, board_id, title, author, content, file_name="", pages=None) -> list[Chunk]:
    """[10장] 본문 청크 + 첨부 PDF 청크 (두 엔진이 같이 씀)"""
    chunks = [Chunk(board_id, title, author, t) for t in chunk_texts(splitter, title, content)]
    if pages:
        chunks += [Chunk(board_id, title, author, t, page=p, file_name=file_name)
                   for p, t in chunk_pages(splitter, title, file_name, pages)]
    return chunks


def source_label(c: Chunk) -> str:
    """[10장] 근거 표시: 첨부 청크면 ' (첨부 a.pdf 3쪽)'"""
    return f" (첨부 {c.file_name} {c.page}쪽)" if c.page else ""


# format_context: LLM 에게 주는 근거에도 파일·쪽 표시
# [12장] 작성일도 함께 보여 줌 → Agent 가 today 결과와 비교해 "어제 올라온 글"처럼 구분할 수 있음
#        (고정 RAG 의 generate 도 이 함수를 쓰므로 근거에 작성일이 같이 보이게 됨, 동작은 그대로)
def format_context(chunks: list[Chunk]) -> str:
    def head(c: Chunk) -> str:
        date = f", 작성일: {c.reg_date[:10]}" if c.reg_date else ""   # 날짜 부분만 (YYYY-MM-DD)
        # source_label 을 빼면 10차시 첨부 PDF 쪽 번호가 근거에서 사라지므로 유지
        return f"[#{c.board_id}] {c.title}{source_label(c)} (작성자: {c.author}{date})"
    return "\n\n".join(f"{head(c)}\n{body_of(c.text)}" for c in chunks)


def body_of(text: str) -> str:
    """청크 앞의 '제목:' 줄을 뗀 본문 (출처 미리보기용)."""
    lines = text.split("\n", 1)
    return lines[1].strip() if len(lines) > 1 and lines[0].startswith("제목:") else text.strip()


def bigrams(text: str) -> set[str]:
    """글자 2개 묶음. 공백·기호는 빼고 소문자로."""
    s = re.sub(r"[^0-9a-zA-Z가-힣]", "", text.lower())
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else ({s} if s else set())


# 질문에서 검색에 도움이 안 되는 말 (스텁 재작성용)
_STOP = ["하나요", "인가요", "있나요", "되나요", "할까요", "어때", "알려줘", "알려 줘", "궁금해", "뭐야", "언제", "어디", "어떻게", "무엇", "?", "？"]

ANSWER_PROMPT = ChatPromptTemplate.from_messages([
    ("system",
     "너는 커뮤니티 게시판 도우미다. 아래 [게시글]에 있는 내용만 근거로 한국어로 짧게 답한다.\n"
     "- 게시글에 없는 내용은 추측하지 말고 '게시판에서 찾지 못했습니다'라고 답한다.\n"
     "- 근거로 쓴 문장 끝에 [#글번호]를 붙인다. 예: 매주 목요일에 모입니다 [#1]\n"
     "- 3문장 이내로 답한다."),
    ("human", "[게시글]\n{context}\n\n[질문]\n{question}"),
])

REWRITE_PROMPT = ChatPromptTemplate.from_messages([
    ("system",
     "사용자 질문을 게시판 검색에 알맞은 짧은 검색 문장으로 바꾼다. "
     "핵심 명사와 키워드만 남기고 한 줄로만 출력한다."),
    ("human", "{question}"),
])

ABSTAIN_MESSAGE = "게시판에서 관련 내용을 찾지 못했습니다. 질문을 바꾸거나 관련 글을 먼저 올려 주세요."


# ───────────────────────── 스텁 엔진 (1~5차시) ─────────────────────────
class StubEngine:
    """OpenAI·Atlas 없이 동작하는 대역. 2-gram 겹침 비율로 점수를 내고, 메모리에 저장합니다."""

    name = "stub"

    def __init__(self, settings: Settings):
        self.splitter = make_splitter(settings)
        self.min_score = settings.stub_min_score
        self.store: dict[int, list[Chunk]] = {}     # board_id → 청크들 (재시작하면 사라짐)

    def index(self, board_id, title, content, author, email, file_name="", pages=None, reg_date=""):
        # [10장] 첨부 PDF 가 있으면 본문 청크 + 쪽별 청크
        chunks = all_chunks(self.splitter, board_id, title, author, content, file_name, pages)
        # [12장] 모든 청크(본문·첨부)에 작성일을 붙여 둠. search() 의 replace(c, score=...) 가 그대로 따라감
        self.store[board_id] = [replace(c, reg_date=reg_date) for c in chunks]   # 수정 시 통째로 교체
        return len(chunks)

    def delete(self, board_id):
        return len(self.store.pop(board_id, []))

    def search(self, query, board_ids, k):
        q = bigrams(query)
        if not q:
            return []
        allowed = set(board_ids)
        scored = []
        for bid, chunks in self.store.items():
            if bid not in allowed:          # 허용목록 밖은 아예 보지 않음
                continue
            for c in chunks:
                score = len(q & bigrams(c.text)) / len(q)
                scored.append(replace(c, score=round(score, 3)))   # [10장] page·file_name 유지
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:k]

    def chunks_of(self, board_ids):
        """[11장] 키워드 검색으로 찾은 글의 청크 전부 (어느 청크를 근거로 쓸지는 hybrid.py 가 고름)."""
        return [c for b in board_ids for c in self.store.get(b, [])]

    def generate(self, question, chunks):
        best = chunks[0]
        body = body_of(best.text).replace("\n", " ")[:150]
        return f"'{best.title}'{source_label(best)} 글에 따르면: {body} [#{best.board_id}]"   # [10장]

    def rewrite(self, question):
        q = question
        for w in _STOP:
            q = q.replace(w, " ")
        return " ".join(q.split()) or question

# Atlas 엔진
class AtlasEngine:
    """OpenAI 임베딩 + MongoDB Atlas Vector Search + ChatOpenAI."""
    name = "atlas"

    def __init__(self, settings: Settings):  # DB, 임베딩, LLM 초기화
        from langchain_mongodb import MongoDBAtlasVectorSearch
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        from pymongo import MongoClient

        if not settings.openai_api_key or not settings.mongodb_uri:
            raise RuntimeError("RAG_ENGINE=atlas 에는 OPENAI_API_KEY 와 MONGODB_URI 가 필요합니다.")

        self.splitter = make_splitter(settings)
        self.min_score = settings.min_score
        self.client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
        self.collection = self.client[settings.mongodb_db][settings.mongodb_collection]

        # OpenAIEmbeddings 객체 생성, 내부 지역 변수 임
        embeddings = OpenAIEmbeddings(
            model=settings.openai_embedding_model,
            dimensions=settings.embedding_dimensions,
            api_key=settings.openai_api_key
        )

        # MongoDBAtlasVectorSearch 객체 생성
        self.store = MongoDBAtlasVectorSearch(
            collection=self.collection,             # MongoDB 컬렉션
            embedding=embeddings,                   # 임베딩 객체
            index_name=settings.atlas_index_name,   # Atlas 벡터 검색 인덱스 이름
            text_key="text",                        # 원본 텍스트를 저장할 필드명
            embedding_key="embedding",              # 임베딩 벡터를 저장할 필드명
            relevance_score_fn="cosine"             # 유사도 계산 방식
        )
        llm = ChatOpenAI(model=settings.openai_chat_model, temperature=0, api_key=settings.openai_api_key)
        # LangChain Runnable 체인: 프롬프트 → 모델 → 문자열 파서
        self.answer_chain = ANSWER_PROMPT | llm | StrOutputParser()      # 질문과 검색된 자료를 이용해 답변을 생성하는 체인
        self.rewrite_chain = REWRITE_PROMPT | llm | StrOutputParser()    # 질문을 LLM을 이용해 다시 작성하는 체인

    # AtlasEngine — index 교체 ("9차시 전 점검" ⑦의 '새 청크 먼저 넣고 예전 청크 삭제' 순서 포함)
    def index(self, board_id, title, content, author, email, file_name="", pages=None, reg_date=""):
        chunks = all_chunks(self.splitter, board_id, title, author, content, file_name, pages)
        version = datetime.now(timezone.utc).isoformat()   # 이번 색인 묶음 표시
        metadatas = [
            {"boardId": board_id, "title": title, "author": author, "owner": email, "chunkNo": i,
             "page": c.page, "fileName": c.file_name, "version": version,   # [10장] page, fileName
             "regDate": reg_date}                                            # [12장] 작성일 (Agent 날짜 비교)
            for i, c in enumerate(chunks)
        ]
        self.store.add_texts([c.text for c in chunks], metadatas=metadatas)   # ① 새 청크 먼저
        self.collection.delete_many({"boardId": board_id, "version": {"$ne": version}})   # ② 성공하면 예전 청크 삭제
        return len(chunks)

    def delete(self, board_id):
        return self.collection.delete_many({"boardId": board_id}).deleted_count

    def search(self, query, board_ids, k):
        if not board_ids:
            return []
        results = self.store.similarity_search_with_score(
            query, k=k, pre_filter={"boardId": {"$in": board_ids}},  # 허용목록 필터 (filter 필드)
        )
        return [
            Chunk(
                board_id=int(doc.metadata["boardId"]),
                title=doc.metadata.get("title", ""),
                author=doc.metadata.get("author", ""),
                text=doc.page_content,
                score=round(float(score), 3),
                page=int(doc.metadata.get("page", 0)),          # [10장]
                file_name=doc.metadata.get("fileName", ""),     # [10장]
                reg_date=doc.metadata.get("regDate", ""),       # [12장] 이 변경 전 색인한 청크는 "" → 재색인 필요
            )
            for doc, score in results
        ]

    def chunks_of(self, board_ids):
        """[11장] 키워드 검색으로 찾은 글의 청크 전부. 벡터는 필요 없으므로 빼고 읽음.
        첫 청크(chunkNo 0)만 쓰면 긴 글에서 키워드가 3번째 청크에 있을 때 엉뚱한 근거가 LLM 에 들어감."""
        if not board_ids:
            return []
        docs = self.collection.find({"boardId": {"$in": board_ids}}, {"embedding": 0}).sort("chunkNo", 1)
        return [Chunk(int(d["boardId"]), d.get("title", ""), d.get("author", ""), d.get("text", ""),
                      page=int(d.get("page", 0)), file_name=d.get("fileName", ""),   # 10차시 첨부 PDF 청크도
                      reg_date=d.get("regDate", "")) for d in docs]

    def generate(self, question, chunks):
        return self.answer_chain.invoke({"question": question, "context": format_context(chunks)})

    def rewrite(self, question):
        return self.rewrite_chain.invoke({"question": question}).strip() or question

def create_engine(settings: Settings):
    if settings.rag_engine == "atlas":
        return AtlasEngine(settings)
    return StubEngine(settings)

