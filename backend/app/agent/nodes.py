import json
from datetime import date, datetime
from decimal import Decimal
from langgraph.config import get_stream_writer

from app.agent import context
from app.agent.state import AgentState, QueryResult
from app.database import QuerySessionLocal, query_engine
from app.services import nl2sql_service, semantic_service


def node_prepare_question(state: AgentState) -> AgentState:
    """结合历史理解问题，返回查询动作或澄清提示。"""
    decision = context.prepare_question(state["question"], state["history"])

    if decision.action == "clarify":
        # 澄清提示直接交给调用方显示。
        return {"action": decision.action, "summary": decision.text}

    return {"action": decision.action, "question": decision.text}


def node_structured_query(state: AgentState) -> AgentState:
    """生成 SQL，通过只读连接校验并执行，返回查询状态更新。"""
    # 未配置只读连接时停止，不能改用业务写连接。
    if query_engine is None:
        raise ValueError("请配置只读查询数据库连接")

    sql = nl2sql_service.generate_sql(state["question"])
    get_stream_writer()("SQL 已生成，正在校验并执行查询")
    # 正常结束或抛出异常时，with 都会关闭本次数据库会话。
    with QuerySessionLocal() as db:
        safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)

    # 保存校验器返回的最终执行 SQL，而不是模型的原始文本。
    return {"sql": safe_sql, "rows": rows, "truncated": truncated}


def node_semantic_query(state: AgentState) -> AgentState:
    """根据已有动作检索商品或评价，并返回数据库中的原文记录。"""
    # 只有两种语义动作进入本节点，动作决定检索对象。
    kind = "product" if state["action"] == "semantic_product" else "review"
    rows = semantic_service.search_records(state["question"], kind)
    # 语义候选不展示生成 SQL，也不使用 SQL 行数截断提示。
    return {"sql": "", "rows": rows, "truncated": False}


def _json_value(value: object) -> str:
    """将查询记录中的金额、日期和时间转换为 JSON 可传输文本。"""
    # 金额保留十进制文本，避免转浮点数造成精度损失。
    if isinstance(value, Decimal):
        return str(value)
    # datetime 也是 date 的子类，先匹配它以保留时分秒。
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("不支持的查询结果类型")


def node_prepare_result(state: AgentState) -> AgentState:
    """读取查询输出，整理表格结构与程序生成的摘要。"""
    rows = state["rows"]
    # 空结果不读取首行；JSON 往返转换金额和日期字段。
    result: QueryResult = {
        "sql": state["sql"],
        "columns": list(rows[0]) if rows else [],
        "rows": json.loads(json.dumps(rows, ensure_ascii=False, default=_json_value)),
        "truncated": state["truncated"],
    }
    # SQL 摘要描述结果行数，不能把聚合的一行当作业务记录总数。
    if state["action"] == "sql":
        summary = f"查询完成，共查询到 {len(rows)} 行；统计值请查看表格。"
        if state["truncated"]:
            summary += " 已达到查询行数上限，可能还有更多记录。"
    else:
        summary = (
            f"找到 {len(rows)} 条相似的语义结果"
            f"（最多展示 {semantic_service.TOP_K} 条，请结合原文判断）"
        )
    return {"result": result, "summary": summary}
