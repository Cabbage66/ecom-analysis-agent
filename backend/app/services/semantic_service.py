import json
from math import sqrt
from sqlalchemy import text
from app.database import QuerySessionLocal, query_engine
from app.config import BASE_DIR, settings
from app.services import embedding_service

INDEX_PATH = BASE_DIR / "data" / "semantic_index.json"
BATCH_SIZE = 16  # 每批处理的文本条数

TOP_K = 5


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


def cosine_similarity(left: list[float], right: list[float]) -> float:
    """接收2个同维度的向量，返回余弦相似度"""
    # cos(a, b) = (a · b) / (|a| × |b|)
    #      = (Σ aᵢ·bᵢ) / (√(Σ aᵢ²) × √(Σ bᵢ²))
    # 参数的 left / right 是来自同一个向量模型的2个等长的浮点向量列表，返回的值介于 -1 和 1之间，越接近1表示越相近
    if not left or len(left) != len(right):
        raise ValueError("向量维度不一致，请重建索引")
    # 把两个相同位置的向量数进行 两两配对  相乘之后再累加求和  得到点积
    dot = sum(a * b for a, b in zip(left, right))
    left_length = sqrt(sum(value * value for value in left))
    right_length = sqrt(sum(value * value for value in right))
    if left_length == 0 or right_length == 0:
        raise ValueError("向量的长度不能为0")
    return dot / (left_length * right_length)


def search_ids(question: str, kind: str) -> list[dict]:
    """按问题和检索的类型，返回相似度降序排序最高的候选ID和分数"""
    # [{"id": 1, "score": 0.81}, {"id": 3, "score": 0.71}]
    if kind not in {"product", "review"}:
        raise ValueError("检索类型只支持商品和评价")
    question = question.strip()
    if not question:
        raise ValueError("检索问题不能为空")
    if not INDEX_PATH.exists():
        raise ValueError("索引文件不存在，请先执行索引重建操作")
    payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    if (
        payload["model"] != settings.EMBEDDING_MODEL
        or payload["base_url"] != settings.EMBEDDING_BASE_URL
    ):
        raise ValueError("向量模型ID或服务地址已变更，请重建索引")
    candidates = [item for item in payload["records"] if item["kind"] == kind]
    if not candidates:
        return []
    vector = embedding_service.embed_texts([question])[0]
    hits = []
    for item in candidates:
        hits.append(
            {"id": item["id"], "score": cosine_similarity(vector, item["vector"])}
        )
    hits.sort(key=lambda item: item["score"], reverse=True)
    return hits[:TOP_K]
