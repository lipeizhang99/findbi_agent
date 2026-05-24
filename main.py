import json
from typing import Any, Dict, Iterable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app.clients.rsbi_client import RsbiClient
from app.core.config import settings
from app.schemas.chat import AgentIntent, AgentResponse, ChatRequest
from app.services.agent_service import AgentService
from app.services.executor_service import PlanExecutorService
from app.services.insight_service import InsightService
from app.services.metadata_service import MetadataService


app = FastAPI(title="FindBI-Agent", version="0.5.0", description="面向 rsbi-os 的模块化 BI Agent 服务")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

rsbi_client = RsbiClient(settings.rsbi_base_url, settings.rsbi_username, settings.rsbi_password, settings.rsbi_request_timeout)
metadata_service = MetadataService(rsbi_client)
executor_service = PlanExecutorService(rsbi_client)
insight_service = InsightService()
agent_service = AgentService(rsbi_client, metadata_service, executor_service, insight_service)


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "service": "FindBI-Agent",
        "version": "0.5.0",
        "rsbi_base_url": settings.rsbi_base_url,
        "rsbi_username_configured": bool(settings.rsbi_username),
        "rsbi_logged_in": rsbi_client.is_logged_in,
        "cookie_names": rsbi_client.cookie_names(),
        "llm_enabled": bool(getattr(insight_service.llm_client, "enabled", False)),
    }


@app.post("/api/agent/chat", response_model=AgentResponse)
def chat(request: ChatRequest) -> AgentResponse:
    return agent_service.chat(request)


@app.post("/api/agent/chat/stream")
def chat_stream(request: ChatRequest):
    if not _should_stream_insight(request):
        response = agent_service.chat(request)
        return StreamingResponse(_json_sse([{"event": "done", "data": response.model_dump()}]), media_type="text/event-stream")
    return StreamingResponse(_stream_insight_events(request), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})


def _should_stream_insight(request: ChatRequest) -> bool:
    action = request.context.get("action")
    if action in {"interpret_chart", "interpret_table", "interpret_plan"}:
        return True
    return agent_service.detect_intent(request.message) == AgentIntent.INSIGHT


def _stream_insight_events(request: ChatRequest) -> Iterable[str]:
    action = request.context.get("action") or "interpret_chart"
    result_type = request.context.get("result_type")
    result_data = request.context.get("result_data")
    analysis_plan = request.context.get("analysis_plan") or {}
    prompt = request.prompt or request.context.get("prompt")
    prompt_config = request.prompt_config or request.context.get("prompt_config") or {}

    if not isinstance(result_data, dict):
        if action == "interpret_table":
            result_type = "table"
            result_data = request.context.get("table_result") or request.context.get("data") or {}
        else:
            result_type = "chart"
            result_data = request.context.get("chart_result") or request.context.get("data") or {}

    try:
        for item in insight_service.stream_insight(result_type or "chart", result_data if isinstance(result_data, dict) else {}, analysis_plan, prompt, prompt_config):
            yield _sse_event(item.get("event", "message"), item.get("data", {}))
    except Exception as exc:
        yield _sse_event("error", {"message": str(exc)})


def _sse_event(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _json_sse(items: Iterable[Dict[str, Any]]) -> Iterable[str]:
    for item in items:
        yield _sse_event(item.get("event", "message"), item.get("data", {}))



if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=settings.port, reload=True)
