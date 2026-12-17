from typing import Any, Literal, TypedDict

QueryAction = Literal["sql", "semantic_product", "semantic_review"]


class QueryResult(TypedDict):
    """供调用方展示的表格数据。"""

    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool


class AgentState(TypedDict, total=False):
    """声明一轮查询中由各步骤逐步补齐的字典字段。"""

    # 进入图之前提供；澄清不进入查询图。
    question: str
    action: QueryAction

    # 查询节点写入，结果整理节点读取。
    sql: str
    rows: list[dict[str, Any]]
    truncated: bool

    # 结果整理节点写入，调用方读取。
    result: QueryResult
    summary: str
