import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Generator

from openai import APIError
from sqlalchemy.orm import Session
from pydantic import ValidationError

from app.agent import context
from app.schemas.chat import ChatMessage
from app.database import QuerySessionLocal, query_engine
from app.services import nl2sql_service, semantic_service, query_router_service

import traceback
import logging
from time import perf_counter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger(__name__)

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
    question: str,
    history: list[ChatMessage],
    user_id: int | None = None,
) -> Generator[str, None, None]:
    """SSE对话  按协议下发一次对话事件"""
    # 空白问题在入口处拒绝，避免继续读取商品名或请求模型。
    if not question.strip():
        yield _sse("error", {"message": "对话内容不能为空"})
        return

    # status 只更新过程区，让页面先显示当前处理步骤。
    yield _sse("status", {"message": "正在判断查询的方式..."})

    try:
        original_question = question.strip()
        # 每次都判断，信息不足时提示补充并结束本轮。
        question_decision = context.prepare_question(original_question, history)
        if question_decision.action == "clarify":
            yield _sse("token", {"content": question_decision.text})
            yield _sse("done", {"result": None})
            return
        question = question_decision.text
        if question != original_question:
            yield _sse("status", {"message": f"结合上下文整理问题：{question}"})

    except ValidationError:
        logger.exception("模型返回的问题判断格式错误")
        yield _sse("error", {"message": "问题判断结果格式不正确，请重试"})
        return
    except ValueError as exc:
        yield _sse("error", {"message": str(exc)})
        return
    except Exception:
        logger.exception("问题判断或查询准备失败")
        yield _sse(
            "error", {"message": "问题判断或查询准备失败，请检查后端的日志和数据库配置"}
        )
        return

    # 英文标识供程序判断，中文名称只用于页面展示。
    # 读取模型动作；澄清已提前返回，其余动作进入查询。
    route = question_decision.action
    # 在处理过程中显示所选查询方式。
    route_label = {
        "sql": "SQL查询",
        "semantic_product": "商品语义检索",
        "semantic_review": "评价语义检索",
    }[route]
    yield _sse("status", {"message": f"查询方式：{route_label}"})

    if route != "sql":
        try:
            # 两种语义动作分别检索商品描述或评价原文。
            kind = "product" if route == "semantic_product" else "review"
            # 展示中文类型，传给检索服务的 kind 仍保留英文值。
            kind_lable = {"product": "商品", "review": "评价"}.get(kind, "数据")
            # 将本轮检索对象告知页面，便于核对分流是否正确。
            yield _sse("status", {"message": f"正在进行{kind_lable}的语义检索"})
            # 将问题向量化、排序候选，并按候选顺序回查原始记录。
            rows = semantic_service.search_records(
                question, kind
            )  # 检索与回查一步完成。

            # 统一结果结构，让两条查询路径复用同一个表格组件。
            result_payload = {
                "sql": "",  # 语义检索没有生成sql，前端可以隐藏sql的语句显示区域
                # 用首行字典的键确定列顺序；没有数据时返回空列。
                "columns": list(rows[0]) if rows else [],
                # 将 Decimal、日期等转成可传输的值，再还原为列表和字典。
                "rows": json.loads(
                    json.dumps(rows, ensure_ascii=False, default=_json_value)
                ),
                "truncated": False,  # 语义结果受 Top K 限制，不使用 SQL 截断标记。
            }
            # 在 try 内提前序列化完成事件，失败时不发送成功摘要。
            done_event = _sse("done", {"result": result_payload})
        except ValueError as exc:
            # 问题或索引检查未通过，发送错误后结束，不进入成功输出。
            yield _sse("error", {"message": str(exc)})
            return
        except Exception:
            # 其他异常返回统一提示，避免向页面暴露内部异常细节。
            yield _sse("error", {"message": "语义检索失败，请检查后端的日志和索引设置"})
            return

        # 异常分支均已 return；能执行到这里说明检索与结果构造成功。
        # 摘要只说明候选数量，是否相关仍需查看原文。
        yield _sse(
            "token",
            {
                "content": f"找到{len(rows)}条相似的语义结果（最多展示 {semantic_service.TOP_K} 条，请结合原文判断）"
            },
        )
        # done 携带表格结果，并触发前端结束加载和计时。
        yield done_event
        return  # 结束本轮，防止同一问题继续进入 SQL 生成。

    # 语义分支已在前面返回，执行到这里说明选择的是 SQL 查询。
    yield _sse("status", {"message": "准备生成查询语句..."})

    try:
        # 保存起始时刻，后面用时间差记录本段处理耗时。
        started = perf_counter()
        # 模型只生成待校验 SQL；返回 UNSUPPORTED 时由服务转为 ValueError。
        sql = nl2sql_service.generate_sql(question)
        logger.info("大模型生成SQL耗时：%.2f 秒", perf_counter() - started)

        # 记录模型原始输出，便于与后面实际执行的安全 SQL 对照。
        logger.info("原始的SQL：%s", sql)
    except ValueError as exc:
        # 模型拒绝查询或配置检查未通过，展示原因后结束。
        yield _sse("error", {"message": str(exc)})
        return
    except APIError:
        # SDK 调用失败与查询条件错误分开提示，便于检查服务和 API 配置。
        yield _sse(
            "error", {"message": "大模型调用失败，请检查服务地址、模型的状态和API余额"}
        )
        return
    except Exception:
        # 其他异常返回统一提示，避免向页面暴露内部异常细节。
        yield _sse("error", {"message": "生成SQL失败，请稍后重试"})
        return

    # 生成成功不代表可以直接执行，下一步仍需校验并限制查询范围。
    yield _sse("status", {"message": "SQL生成成功，正在做结构校验"})

    try:
        # 没有只读查询引擎时拒绝执行，避免使用未配置的数据库会话。
        if query_engine is None:
            raise ValueError("请配置只读查询数据库连接")
        # 独立管理只读查询会话；离开 with 后释放会话资源。
        with QuerySessionLocal() as db:
            started = perf_counter()
            # 校验 SQL、补充行数与超时限制后执行，返回查询结果和截断标记。
            safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)
            logger.info("SQL校验和执行查询耗时：%.2f 秒", perf_counter() - started)
        # 统一结果结构，让两条查询路径复用同一个表格组件。
        result_payload = {
            # 展示实际执行的 SQL，而不是模型尚未校验的原始输出。
            "sql": safe_sql,
            # 用首行字典的键确定列顺序；没有数据时返回空列。
            "columns": list(rows[0]) if rows else [],
            # 将 Decimal、日期等转成可传输的值，再还原为列表和字典。
            "rows": json.loads(
                json.dumps(rows, ensure_ascii=False, default=_json_value)
            ),
            "truncated": truncated,
        }
        # 在 try 内提前序列化完成事件，失败时不发送成功摘要。
        done_event = _sse("done", {"result": result_payload})
    except ValueError as exc:
        # SQL 校验或业务条件检查失败，报错后结束，不回退到语义检索。
        yield _sse("error", {"message": str(exc)})
        return
    except Exception as exc:
        # 其他异常返回统一提示，避免向页面暴露内部异常细节；在后端输出完整异常。
        traceback.print_exception(exc)
        yield _sse("error", {"message": "执行查询操作异常，请稍后重试"})
        return
    # 只有查询和结果序列化均成功，才发送下面的成功摘要。
    yield _sse("status", {"message": "查询成功，正在整理结果"})
    # len(rows) 是返回行数；聚合查询的业务总量应读取表格中的统计字段。
    summary = f"查询完成，共查询到 {len(rows)}行；统计值请查看表格"
    # 取满行数上限可能仍有更多数据，提示截断但不把它说成确定事实。
    if truncated:
        summary += "已达到查询行数的上限，可能还有更多记录"
    # token.content 使用字符串，由前端追加到回答区。
    yield _sse("token", {"content": summary})

    # done 携带表格结果，并触发前端结束加载和计时。
    yield done_event
