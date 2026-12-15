from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import ValidationError
from pdf_reader import PdfError, read_pdf_pages


# 프로그램의 메인 역할을 함
# 1. 서버 초기화: 설정, RAG엔진, LangGraph를 최초 생성
# 2. 서비스 인증: Spring Boot가 전달하는 서비스 트큰 검증
# 3. 게시글 색인: /index로 전달받은 게시글 저장
# 4. 게시글 삭제: /index/{board_id}로 색인 데이터 삭제
# 5. AI 질의: /query로 전달받은 질문 처리

import logging  # 서버 실행 정보 및 오류 기록
import secrets  # 서버 토큰 안정 비교
from contextlib import asynccontextmanager  # 서버 시작 및 종료 시 작업 관리
# Depends: API 요청 전에 인증 함수 실행, Request: 현재 요청 및 앱 상태 접근
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool  # 동기 함수를 별도 스레드 풀에서 실행

from engine import create_engine
from graph import build_graph, run_graph
from schemas import DeleteResponse, IndexResponse, IndexRequest, QueryResponse, QueryRequest
from settings import Settings
from spring_client import SpringClient  # [11장] FastAPI → Spring 내부 API

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s")
log = logging.getLogger("rag")

@asynccontextmanager  # 서버의 시작과 종료 시점을 구부하여 초기화 및 정리 작업을 수행
async def lifespan(app: FastAPI):
    # 서버 시작 시 한 번: 설정 → 엔진 → 그래프 (요청마다 만들지 않음)
    settings = Settings()
    engine = create_engine(settings)
    app.state.settings = settings
    app.state.engine = engine
    spring = SpringClient(settings)                     # [11장] 키워드 검색·[12장] 상품 조회
    app.state.spring = spring
    app.state.graph = build_graph(engine, settings, spring)
    app.state.agent = None
    if settings.rag_mode == "agent":                    # [12장] Agent 모드: LLM 이 도구를 골라 답함
        from agent import build_agent                   # 필요할 때만 import (rag 모드는 OpenAI 키 없이도 뜸)
        app.state.agent = build_agent(engine, settings, spring)
    log.info("RAG 엔진 준비 완료: engine=%s mode=%s", engine.name, settings.rag_mode)
    yield
    spring.close()
    client = getattr(engine, "client", None)      # Atlas 엔진이면 MongoClient 정리
    if client is not None:
        client.close()

app = FastAPI(title="Board RAG AI Service", lifespan=lifespan)

# 외부에서 전달된 서비스 토큰이 서버에 설정된 토큰과 같은지 확인
def verify_token(request: Request, x_service_token: str = Header(default="")) -> None:
    expected = request.app.state.settings.service_token
    if not secrets.compare_digest(x_service_token, expected):
        raise HTTPException(status_code=401, detail="서비스 토큰이 올바르지 않습니다.")


@app.get("/health")
def health(request: Request):
    # [12장] 모드도 표시: RAG_MODE=agent 로 바꾼 뒤 재시작이 됐는지 여기서 확인
    return {"status": "OK", "engine": request.app.state.engine.name, "mode": request.app.state.settings.rag_mode}

# 게시글 등록 및 수정 시 Spring Boot가 호출하는 API
@app.post("/index", response_model=IndexResponse, dependencies=[Depends(verify_token)])
async def index(req: IndexRequest, request: Request):
    engine = request.app.state.engine
    try:
        # [12장] 키워드로! 위치 인자로 넘기면 file_name 자리에 작성일이 들어감
        n = await run_in_threadpool(engine.index, req.board_id, req.title, req.content, req.author, req.email,
                                    reg_date=req.reg_date or "")
    except Exception as e:
        log.exception("색인 실패")
        raise HTTPException(status_code=502, detail=f"색인 실패: {type(e).__name__}") from e
    return IndexResponse(board_id=req.board_id, chunks=n)

# 게시글 삭제 시 호출
@app.delete("/index/{board_id}", response_model=DeleteResponse, dependencies=[Depends(verify_token)])
async def delete(board_id: int, request: Request):
    engine = request.app.state.engine
    try:
        n = await run_in_threadpool(engine.delete, board_id)
    except Exception as e:
        log.exception("삭제 실패")
        raise HTTPException(status_code=502, detail=f"삭제 실패: {type(e).__name__}") from e
    return DeleteResponse(board_id=board_id, deleted=n)

# AI 질문 처리 API
@app.post("/query", response_model=QueryResponse, dependencies=[Depends(verify_token)])
async def query(req: QueryRequest, request: Request):
    graph = request.app.state.graph
    agent = getattr(request.app.state, "agent", None)
    try:
        if agent is not None:                           # [12장] Agent 가 도구를 골라 답함 (응답 형식은 고정 RAG 와 같음)
            result = await run_in_threadpool(agent.run, req.question, req.board_ids, req.top_k)
        else:                                           # 고정 RAG 그래프 (retrieve → grade → generate)
            result = await run_in_threadpool(run_graph, graph, req.question, req.board_ids, req.top_k)
    except Exception as e:
        log.exception("질의 실패")
        raise HTTPException(status_code=502, detail=f"질의 실패: {type(e).__name__}") from e
    return QueryResponse(
        answer=result["answer"],
        abstained=result["abstained"],
        sources=result.get("sources", []),
        trace=result["trace"],
    )

# [10장] 첨부 PDF 가 있는 게시글 색인 (multipart: meta=IndexRequest JSON, fileName, file=PDF)
@app.post("/index/file", response_model=IndexResponse, dependencies=[Depends(verify_token)])
async def index_file(request: Request, meta: str = Form(...), file: UploadFile = File(...),
                     file_name: str = Form("", alias="fileName")):   # 한글 이름은 본문 값으로 받음
    settings, engine = request.app.state.settings, request.app.state.engine
    try:
        req = IndexRequest.model_validate_json(meta)       # /index 와 같은 검증 규칙
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=f"meta 형식 오류: {e.error_count()}건") from e

    data = await file.read(settings.pdf_max_mb * 1024 * 1024 + 1)
    if len(data) > settings.pdf_max_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"PDF 는 {settings.pdf_max_mb}MB 까지 색인합니다.")
    try:
        pages = await run_in_threadpool(read_pdf_pages, data, settings.pdf_max_pages)
        n = await run_in_threadpool(engine.index, req.board_id, req.title, req.content, req.author, req.email,
                                    file_name=file_name or file.filename or "첨부.pdf", pages=pages,
                                    reg_date=req.reg_date or "")   # [12장] meta 의 regDate 도 같이
    except PdfError as e:                                   # 사용자가 고칠 수 있는 문제 → 사유를 그대로
        raise HTTPException(status_code=422, detail=str(e)) from e
    except Exception as e:
        log.exception("첨부 색인 실패")
        raise HTTPException(status_code=502, detail=f"색인 실패: {type(e).__name__}") from e
    log.info("첨부 색인: board=%s file=%s pages=%s chunks=%s", req.board_id, file_name, len(pages), n)
    return IndexResponse(board_id=req.board_id, chunks=n)