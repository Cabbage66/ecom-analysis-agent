# 「新增」描述回查记录中随列变化的值。
from typing import Any

from sqlalchemy import bindparam, text

from app.database import QuerySessionLocal, query_engine
from app.services import embedding_service

# 「新增」将集合操作交给向量库模块。
from app.vectorstore import chroma_store

EMBEDDING_BATCH_SIZE = 16
TOP_K = 5


def rebuild_index() -> int:
    """读取商品和评价，用当前数据重建向量集合。"""
    if query_engine is None:
        raise ValueError("请先配置 QUERY_DATABASE_URL")

    with QuerySessionLocal() as db:
        products = (
            db.execute(
                text("SELECT id, name, category, description FROM products ORDER BY id")
            )
            .mappings()
            .all()
        )
        reviews = (
            db.execute(
                text(
                    "SELECT r.id, r.product_id, p.name, r.content "
                    "FROM reviews AS r JOIN products AS p ON p.id = r.product_id "
                    "ORDER BY r.id"
                )
            )
            .mappings()
            .all()
        )

    documents: list[chroma_store.IndexDocument] = []
    for product in products:
        documents.append(
            {
                "id": f"product:{product['id']}",
                "text": (
                    f"商品：{product['name']}；类目：{product['category']}；"
                    f"描述：{product['description']}"
                ),
                "metadata": {
                    "doc_type": "product",
                    "business_id": product["id"],
                    "product_id": product["id"],
                },
            }
        )
    for review in reviews:
        documents.append(
            {
                "id": f"review:{review['id']}",
                "text": f"商品：{review['name']}；评价{review['content']}",
                "metadata": {
                    "doc_type": "review",
                    "business_id": review["id"],
                    "product_id": review["product_id"],
                },
            }
        )
    if not documents:
        raise ValueError("没有可建立索引的商品或评价")

    vectors: list[list[float]] = []
    for start in range(0, len(documents), EMBEDDING_BATCH_SIZE):
        batch = documents[start : start + EMBEDDING_BATCH_SIZE]
        vectors.extend(embedding_service.embed_texts([item["text"] for item in batch]))
    return chroma_store.replace_documents(documents, vectors)


def search_ids(
    question: str,
    kind: str,
    product_ids: list[int] | None = None,
) -> list[chroma_store.SearchHit]:
    """将问题向量化，按类型和商品范围检索候选。"""
    if kind not in {"product", "review"}:
        raise ValueError("检索类型只支持商品和评价")
    question = question.strip()
    if not question:
        raise ValueError("检索问题不能为空")
    if product_ids == []:
        return []

    collection = chroma_store.open_collection()
    vector = embedding_service.embed_texts([question])[0]
    return chroma_store.search(collection, vector, kind, TOP_K, product_ids)


# 两条回查 SQL 固定不变，用 :ids 占位符接收候选 ID 列表；占位符由 SQLAlchemy 绑定，不做字符串拼接。
DETAIL_SQL = {
    # 商品：名称、类目、描述与价格。
    "product": "SELECT id, name, category, description, price FROM products WHERE id IN :ids",
    # 评价：带上所属商品名，便于阅读原文时判断评价对象。
    "review": (
        "SELECT r.id, r.product_id, p.name AS product_name, r.rating, r.content "
        "FROM reviews AS r JOIN products AS p ON p.id = r.product_id WHERE r.id IN :ids"
    ),
}


def search_records(
    question: str,
    kind: str,
    product_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """回查候选的当前业务记录，保留相似度顺序。"""
    if query_engine is None:
        raise ValueError("请先配置 QUERY_DATABASE_URL")
    hits = search_ids(question, kind, product_ids)
    if not hits:
        return []  # 没有候选就不必连接数据库。
    # expanding=True 让 IN 按列表长度生成对应个数的占位符，列表内容以参数方式绑定。
    statement = text(DETAIL_SQL[kind]).bindparams(bindparam("ids", expanding=True))
    with QuerySessionLocal() as db:
        # db.execute 的第二个参数提供占位符的值，即候选 ID 列表。
        result = db.execute(statement, {"ids": [item["id"] for item in hits]})
        # 转成 {id: 整行字典}，便于下面按 hits 的顺序取用。
        records = {row["id"]: dict(row) for row in result.mappings().all()}
    rows = []
    # IN 不保证返回顺序，按 hits 的排序逐条取回记录。
    for hit in hits:
        row = records.get(hit["id"])
        if row is not None:  # 记录可能已被删除，库中查不到就跳过。
            rows.append(
                {"id": row["id"], "similarity": round(hit["score"], 4), **row}
            )  # 展示保留四位小数，排序用原分数。
    return rows
