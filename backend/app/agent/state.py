from typing import Any, Literal, TypedDict

from app.schemas.chat import ChatMessage

AnalysisAction = Literal["sql", "semantic_product", "semantic_review", "clarify"]


class QueryResult(TypedDict):
    """供调用方展示的表格数据。"""

    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool


class AgentState(TypedDict, total=False):
    """声明一轮分析中各节点读写的字段。"""

    # 调用方传入原始问题和历史。
    question: str
    history: list[ChatMessage]

    # 问题理解节点写入动作。需要查询时，还会更新 question。
    action: AnalysisAction

    # 查询节点写入，结果整理节点读取。
    sql: str
    rows: list[dict[str, Any]]
    truncated: bool

    # 结果整理节点写入，调用方读取。
    result: QueryResult

    # 澄清时保存补充提示，查询结束时保存结果摘要。
    summary: str
