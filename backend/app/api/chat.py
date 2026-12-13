from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.dependencies.auth import get_current_user
from app.models.user import User
from app.schemas.chat import ChatRequest
from app.services import chat_service

router = APIRouter(prefix="/chat", tags=["AI对话"])


@router.post(
    "/stream",
    summary="流式分析电商数据",
    description="读取当前问题与近期历史，返回查询过程、回答和结果表格。",
)
def chat_stream(
    body: ChatRequest, current_user: Annotated[User, Depends(get_current_user)]
):
    """认证负责身份，history 只提供本轮查询的上下文。"""
    return StreamingResponse(
        # 将校验后的消息对象交给查询服务
        chat_service.stream_chat(
            question=body.question,
            history=body.history,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
