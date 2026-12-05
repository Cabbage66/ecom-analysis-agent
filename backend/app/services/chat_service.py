import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Generator

from openai import APIError
from sqlalchemy.orm import Session

from app.database import QuerySessionLocal, query_engine
from app.services import nl2sql_service

import logging
from time import perf_counter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# FIXED_REPLY = "已经接收到问题：{question}，当前为对话骨架，未接入大模型"


def _json_value(value: Any) -> str:
    """将金额和日期转为可传输文本，其他不支持的类型抛出异常。"""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("不支持的查询结果类型")


def _sse(event: str, data: dict[str, Any]) -> str:
    """按sse的标准格式拼接事件输出，event行+data行+空行"""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata:{payload}\n\n"


def _reply_chunks(text: str, size: int = 8) -> Generator[str, None, None]:
    """顺序返回回复片段"""
    for i in range(0, len(text), size):
        yield text[i : i + size]


def stream_chat(
    question: str, user_id: int | None = None
) -> Generator[str, None, None]:
    """SSE对话  按协议下发一次对话事件"""
    # 空白问题直接报错并结束，避免继续调用模型。
    if not question.strip():
        yield _sse("error", {"message": "对话内容不能为空"})
        return

    yield _sse("status", {"message": "已经收到问题，准备生成查询语句..."})

    try:
        started = perf_counter()
        sql = nl2sql_service.generate_sql(question)
        logging.info("SQL 生成耗时：%.2f 秒", perf_counter() - started)
        logging.info("模型原始 SQL：%s", sql)
    except ValueError as exc:
        yield _sse("error", {"message": str(exc)})
        return
    except APIError:
        yield _sse(
            "error", {"message": "大模型调用失败，请检查服务地址、模型的状态和API余额"}
        )
        return
    except Exception:
        yield _sse("error", {"message": "生成SQL失败，请稍后重试"})
        return

    yield _sse("status", {"message": "SQL生成成功，正在做结构校验"})

    print(f"原始的SQL=================：{sql}")

    try:
        if query_engine is None:
            raise ValueError("请配置只读查询数据库连接")
        started = perf_counter()
        with QuerySessionLocal() as db:
            safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)
        logging.info("校验与查询耗时：%.2f 秒", perf_counter() - started)

        result_payload = {
            "sql": safe_sql,
            "columns": list(rows[0]) if rows else [],
            "rows": json.loads(
                json.dumps(rows, ensure_ascii=False, default=_json_value)
            ),
            "truncated": truncated,
        }
    except ValueError as exc:
        yield _sse("error", {"message": str(exc)})
        return
    except Exception:
        logging.exception("查询结果处理失败")
        yield _sse("error", {"message": "查询处理失败，请检查后端日志"})
        return
    yield _sse("status", {"message": "查询成功，正在整理结果"})
    summary = f"查询完成，共查询到 {len(rows)} 行"
    yield _sse("token", {"content": summary})

    yield _sse("done", {"result": result_payload})
