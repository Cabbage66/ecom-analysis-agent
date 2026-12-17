import json
import logging
from collections.abc import Generator
from typing import Any

from openai import APIError
from pydantic import ValidationError

from app.agent import graph
from app.agent.state import AgentState
from app.schemas.chat import ChatMessage

logger = logging.getLogger(__name__)
analysis_graph = graph.build_analysis_graph()

QUERY_LABELS = {
    "sql": "SQL 查询",
    "semantic_product": "商品语义检索",
    "semantic_review": "评价语义检索",
}


def _sse(event: str, data: dict[str, Any]) -> str:
    """将事件名称和数据编码为一条 SSE 消息。"""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def stream_chat(
    question: str,
    history: list[ChatMessage],
) -> Generator[str, None, None]:
    """运行分析图，将执行进度和终态转换为 SSE 事件。"""
    question = question.strip()
    if not question:
        yield _sse("error", {"message": "对话内容不能为空"})
        return

    yield _sse("status", {"message": "正在理解查询问题..."})

    initial_state: AgentState = {"question": question, "history": history}
    output: AgentState = {}
    try:
        for part in analysis_graph.stream(
            initial_state,
            stream_mode=["custom", "updates"],
            version="v2",
        ):
            if part["type"] == "custom":
                yield _sse("status", {"message": part["data"]})
                continue

            updates = part["data"]
            if "prepare_question" in updates:
                decision: AgentState = updates["prepare_question"]
                action = decision["action"]
                if action == "clarify":
                    output = decision
                else:
                    if decision["question"] != question:
                        yield _sse(
                            "status",
                            {"message": f"结合上下文整理问题：{decision['question']}"},
                        )
                    yield _sse(
                        "status", {"message": f"查询方式：{QUERY_LABELS[action]}"}
                    )
            elif "prepare_result" in updates:
                output = updates["prepare_result"]

        # 等图正常结束，再发送本轮摘要和结果。
        token_event = _sse("token", {"content": output["summary"]})
        done_event = _sse("done", {"result": output.get("result")})
    except ValidationError:
        logger.exception("模型返回的问题判断格式错误")
        yield _sse("error", {"message": "问题判断结果格式不正确，请重试"})
        return
    except ValueError as exc:
        yield _sse("error", {"message": str(exc)})
        return
    except APIError:
        logger.exception("模型调用失败")
        yield _sse("error", {"message": "模型调用失败，请检查模型配置或稍后重试"})
        return
    except Exception:
        logger.exception("分析图执行失败")
        yield _sse("error", {"message": "查询失败，请稍后重试"})
        return

    yield token_event
    yield done_event
