import json
from sqlalchemy import text
from app.database import QuerySessionLocal, query_engine
from app.config import BASE_DIR, settings
from app.services import embedding_service

INDEX_PATH = BASE_DIR / "data" / "semantic_index.json"
BATCH_SIZE = 16  # 每批处理的文本条数


def rebuild_index() -> int:
    """读取商品和评价的数据，返回索引的记录的数量"""
    if query_engine is None:
        raise ValueError("请先配置数据库只读查询链接")
    with QuerySessionLocal() as db:
        products = (
            db.execute(
                text(
                    "SELECT id, name, category, description, price from  products ORDER BY id ASC"
                )
            )
            .mappings()
            .all()
        )
        reviews = (
            db.execute(
                text(
                    "SELECT r.id, p.name, r.content from reviews r join products p on r.product_id = p.id ORDER BY r.id ASC"
                )
            )
            .mappings()
            .all()
        )
    documents = []
    for product in products:
        documents.append(
            {
                "kind": "product",
                "id": product["id"],
                "text": f"商品：{product['name']}；类目：{product['category']}；描述：{product['description']}",
            }
        )
    for review in reviews:
        documents.append(
            {
                "kind": "review",
                "id": review["id"],
                "text": f"商品：{review['name']}；评价{review['content']}",
            }
        )
    if not documents:
        raise ValueError("没有可建立索引的商品或评论")
    records = []

    for start in range(0, len(documents), BATCH_SIZE):
        batch_texts = documents[
            start : start + BATCH_SIZE
        ]  # 依次取 [0:16]、[16:32] 等批次。
        # 对一批文本进行向量化处理
        vectors = embedding_service.embed_texts([item["text"] for item in batch_texts])
        for item, vector in zip(batch_texts, vectors):
            records.append({"kind": item["kind"], "id": item["id"], "vector": vector})
    payload = {
        "model": settings.EMBEDDING_MODEL,
        "base_url": settings.EMBEDDING_BASE_URL,
        "records": records,
    }
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)  # 创建父级的data目录
    temporary = INDEX_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(INDEX_PATH)
    return len(records)
