import re

from sqlalchemy import text

from app.database import QuerySessionLocal, query_engine

# 编号、统计与明确筛选条件优先交给 SQL，避免拿五条候选代替全量查询。
STRUCTURED_PATTERN = re.compile(
    r"订单|(?<![A-Za-z0-9])EO\d{6,}(?![A-Za-z0-9])|库存|价格|售价|销量|销售额|金额|"
    r"(?:商品|产品|评价|评论)\s*(?:id|编号)\s*[:：=]?\s*\d+|"
    r"统计|数量|总数|总计|总共|合计|平均|排名|最多|最少|最高|最低|占比|多少|几\s*[个条笔件]|"
    r"低分|上架|下架|待复核|"
    r"(?:评分|星级)\s*(?:[<>=≤≥]+|低于|高于|不超过|不少于)?\s*\d|"
    r"[1-5一二两三四五]\s*(?:分(?!\s*钟)|星)|\d+(?:\.\d+)?\s*元|"
    r"(?:最近|过去|近)\s*[0-9一二两三四五六七八九十]+\s*(?:天|日|周|月)|"
    r"今天|昨天|本周|上周|本月|上月|今年|\d{4}[-年]\d{1,2}",
    re.IGNORECASE,
)


def load_product_names() -> list[str]:
    """读取当前商品完整名称，供路由判断问题是否点名商品。"""
    # 没有只读连接就无法读取名称，直接提示配置，不把查询失败当成没有商品。
    if query_engine is None:
        raise ValueError("请先配置 QUERY_DATABASE_URL")
    with QuerySessionLocal() as db:
        return list(db.execute(text("SELECT name FROM products ORDER BY id")).scalars())


def decide_query_route(question: str, product_names: list[str]) -> dict[str, str]:
    """接收问题和已知商品名，返回查询方式、语义类型及选择理由。"""
    question = question.strip()
    # 空问题无法选择查询方式，拒绝后不调用任何模型。
    if not question:
        raise ValueError("对话内容不能为空")

    # 明确条件优先，不能用语义候选的数量和内容冒充筛选或统计结果。
    if STRUCTURED_PATTERN.search(question):
        return {"route": "sql", "kind": "", "reason": "检测到编号、统计或明确筛选条件"}

    # 点名完整商品时可按名称精确查询；空名称不参与匹配。
    if any(name and name in question for name in product_names):
        return {"route": "sql", "kind": "", "reason": "检测到完整商品名"}

    # 同时提到商品和评价时，以评价为检索对象，避免返回商品描述。
    if "评价" in question or "评论" in question:
        return {"route": "semantic", "kind": "review", "reason": "按评价内容的含义检索"}

    # 没有明确条件且在寻找商品时，使用商品描述向量。
    if "商品" in question or "产品" in question:
        return {
            "route": "semantic",
            "kind": "product",
            "reason": "按商品描述的含义检索",
        }

    return {
        "route": "semantic",
        "kind": "review",
        "reason": "未识别到明确条件，默认检索评价",
    }
