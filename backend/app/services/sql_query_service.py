"""SQL 查询的校验与执行；自然语言生成 SQL 仍由 nl2sql_service 负责。

调用方可直接执行 execute_select(db, sql)，无需先调用 validate_sql。
两种入口共用 _validated_select，始终复用同一棵查询树：
清理并解析一次 → 校验一次 → 限制行数 → 最后生成 SQL。
"""

import logging
import re

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

logger = logging.getLogger(__name__)

TABLE_WHITELIST = {"products", "orders", "reviews"}
DEFAULT_ROW_LIMIT = 20
MAX_ROW_LIMIT = 200
QUERY_TIMEOUT_MS = 5000

FORBIDDEN_NODE_TYPES = (
    exp.DDL,
    exp.DML,
    exp.Into,
    exp.Lock,
    exp.With,
    exp.Hint,
    exp.SetOperation,
    exp.Parameter,
    exp.SessionParameter,
)

ALLOWED_FUNCTION_TYPES = (
    exp.Count,
    exp.Sum,
    exp.Avg,
    exp.Min,
    exp.Max,
    exp.Coalesce,
    exp.And,
    exp.Or,  # SQLGlot 也将逻辑连接视为函数。
)


def _parse_select(sql: str) -> exp.Select:
    """清理模型输出并解析一次，只接受单条 SELECT。"""
    cleaned = sql.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:sql)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    cleaned = cleaned.strip().rstrip(";")
    if not cleaned:
        raise ValueError("生成的 SQL 为空")

    try:
        statements = [item for item in parse(cleaned, read="mysql") if item is not None]
    except SqlglotError as exc:
        raise ValueError("SQL 无法解析，请重试") from exc
    if len(statements) != 1:
        raise ValueError("只允许执行单条查询语句")

    query = statements[0]
    if not isinstance(query, exp.Select):
        raise ValueError("只允许执行查询语句（SELECT）")
    return query


def _outer_limit(query: exp.Select) -> int | None:
    """只读取外层 LIMIT；子查询的 LIMIT 保持原样。"""
    limit = query.args.get("limit")
    if limit is None:
        return None

    count = limit.expression
    if not isinstance(count, exp.Literal) or not count.is_int or int(count.this) < 0:
        raise ValueError("LIMIT 必须是非负整数")
    return int(count.this)


def _validated_select(sql: str) -> tuple[exp.Select, int | None]:
    """返回校验后的查询树和行数上限，避免转成 SQL 后再解析。

    一次遍历校验结构、函数和表名，覆盖子查询；已有 LIMIT 在这里封顶。
    未指定 LIMIT 时保留 None，由执行入口补默认值。
    """
    query = _parse_select(sql)
    has_table = False
    for node in query.walk():
        if isinstance(node, FORBIDDEN_NODE_TYPES):
            raise ValueError("查询包含禁止或暂不支持的 SQL 结构")
        if isinstance(node, exp.Func) and type(node) not in ALLOWED_FUNCTION_TYPES:
            raise ValueError("查询包含不支持的函数")
        if isinstance(node, exp.Table):
            has_table = True
            if node.db or node.catalog or not isinstance(node.this, exp.Identifier):
                raise ValueError("不允许访问其他数据库或动态表名")
            if node.name.lower() not in TABLE_WHITELIST:
                raise ValueError(f"表 `{node.name}` 不在白名单内")
    if not has_table:
        raise ValueError("SQL 中未识别到表名")

    count = _outer_limit(query)
    if count is not None:
        count = min(count, MAX_ROW_LIMIT)
        query.limit(count, copy=False)
    return query, count


def validate_sql(sql: str) -> str:
    """仅校验并返回规范化 SQL，不补默认 LIMIT、不访问数据库。"""
    query, _ = _validated_select(sql)
    return query.sql(dialect="mysql", comments=False)


def execute_select(
    db: Session, sql: str, limit: int = DEFAULT_ROW_LIMIT
) -> tuple[str, list[dict], bool]:
    """校验并执行，返回（最终 SQL、行列表、可能被截断）。

    limit 仅用于 SQL 没有外层 LIMIT 时，所有查询最多返回 200 行。
    truncated 表示取满行数上限，不能据此确认数据库中还有更多行。
    """
    query, effective_limit = _validated_select(sql)
    if effective_limit is None:
        effective_limit = min(max(0, limit), MAX_ROW_LIMIT)
        query.limit(effective_limit, copy=False)

    # 由服务添加超时提示；直接修改查询树，最后统一生成一次 SQL。
    query.set(
        "hint",
        exp.Hint(
            expressions=[
                exp.Anonymous(
                    this="MAX_EXECUTION_TIME",
                    expressions=[exp.Literal.number(QUERY_TIMEOUT_MS)],
                )
            ]
        ),
    )
    safe_sql = query.sql(dialect="mysql", comments=False)

    try:
        with db.execute(text(safe_sql)) as result:
            rows = [dict(row) for row in result.mappings().fetchmany(effective_limit)]
    except Exception as exc:
        logger.exception("SQL 查询执行失败")
        raise ValueError("查询执行失败，请检查后端终端或联系管理员") from exc

    truncated = effective_limit > 0 and len(rows) >= effective_limit
    return safe_sql, rows, truncated
