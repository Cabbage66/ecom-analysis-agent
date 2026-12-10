# 15. 从手写向量检索迁移到 Chroma

[课程目录](README.md) · [HTML 版本](../HTML/lesson-15.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/454b7ee2268343a28162ea1b8879c321?pane=note)

上一节的对话页已经能查商品和评价。后端做语义检索时，会读取 JSON 索引，用 Python 逐条比较向量，再用命中的编号到 MySQL 查回记录。

本节把这段检索交给本地 Chroma，并给评价加上所属商品编号。这样，后端既能搜全部评价，也能只在指定商品的评价里找答案。

## 1. 一条评价要存哪些数据

假设「轻云运动跑鞋」的商品编号是 1，评价 28 写着「平时穿 42 码，这双得买小一码」。要找这款鞋关于「尺码偏大」的评价，检索分两步：先按商品编号把范围限定到这款鞋的评价，再比较问题和评价的向量。即使另一款鞋有完全相同的评价，也不会混进结果。

Chroma 把一组可检索的记录称为集合。本项目用一个集合保存商品和评价。每条记录都有检索文本和百炼生成的向量，还需要以下标识：

| 字段 | 商品示例 | 评价示例 | 用途 |
| --- | --- | --- | --- |
| 文档 ID（`IndexDocument.id`） | `product:1` | `review:28` | 在集合中唯一标识记录，前缀区分商品和评价 |
| `doc_type` | `product` | `review` | 限定搜索商品还是评价 |
| `product_id` | `1` | `1` | 限定要搜索的商品 |
| `business_id` | `1` | `28` | 到 MySQL 回查商品或评价 |

在这个例子里，商品编号 `1` 决定搜索范围。命中评价后，后端用评价编号 `28` 从 MySQL 查出原文、评分和商品名称，交给对话页展示。

## 2. 安装 Chroma 并配置存储目录

在 `backend` 目录安装 Chroma：

```powershell
pip install chromadb==1.5.9
```

在 `backend/app/config.py` 的 `Settings` 类中，紧接向量模型配置添加两项：

```python
    # 「新增」本地索引的存储目录与集合名
    CHROMA_PERSIST_DIR: str = "data/chroma"
    CHROMA_COLLECTION: str = "ecom_texts"
```

在同一文件的 `settings = Settings()` 下方添加：

```python
# 「新增」以 backend 为基准定位索引目录
CHROMA_DIR = BASE_DIR / settings.CHROMA_PERSIST_DIR
```

这样，建索引和重启后查询都会打开 `backend/data/chroma` 下的 `ecom_texts` 集合。

## 3. 写入 Chroma 并构建索引

### 3.1 在 `chroma_store.py` 中定义文档和客户端

在 `backend/app` 下新建 `vectorstore` 目录，再新建 `chroma_store.py` 并写入以下内容。`PersistentClient` 把集合保存在本地磁盘，适合本课的本机开发环境。集合接收已有向量模型生成的向量，因此创建和打开时都传入 `embedding_function=None`。[Chroma 客户端文档（英文）](https://docs.trychroma.com/reference/python/client)

```python
from functools import lru_cache
from math import isfinite
from threading import Lock
from typing import TypedDict

import chromadb
from chromadb.api.types import Metadata, Where
from chromadb.errors import NotFoundError

from app.config import CHROMA_DIR, settings


class IndexDocument(TypedDict):
    """集合中的文档编号、检索文本及元数据。"""

    id: str
    text: str
    metadata: Metadata
```

接着在同一文件末尾添加获取本地客户端的代码。写入和查询都通过这个客户端访问磁盘上的集合。

```python
_client_lock = Lock()


@lru_cache(maxsize=1)
def _create_client() -> chromadb.ClientAPI:
    """创建写入本地目录的 Chroma 客户端。"""
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def _get_client() -> chromadb.ClientAPI:
    """在当前进程中复用同一个客户端。"""
    # 串行完成首次创建，避免同时进来的请求各自初始化客户端。
    with _client_lock:
        return _create_client()
```

### 3.2 在同一文件中实现集合重建

在 `chroma_store.py` 末尾添加向量校验函数。`vector_size` 是每条向量里的数值个数。建库时取第一条向量的长度，再检查其余向量是否同样长。

```python
def _validate_vectors(vectors: list[list[float]], vector_size: int) -> None:
    """拒绝无法参与余弦比较的向量。"""
    if vector_size <= 0 or any(
        len(vector) != vector_size
        or not all(isfinite(value) for value in vector)
        or not any(vector)
        for vector in vectors
    ):
        raise ValueError("向量为空、维度不一致或数值无效，请检查向量模型")
```

在同一文件末尾添加 `replace_documents()`。以评价 28 为例，`add()` 将文档 ID `review:28`、评价文本、商品编号等元数据和百炼生成的向量一起写入集合。同一批里的四组数据按位置对应。Chroma 每批能写多少条，由 `client.get_max_batch_size()` 返回。

```python
def replace_documents(
    documents: list[IndexDocument], vectors: list[list[float]],
) -> int:
    """用当前文档和向量重建本项目的集合。"""
    if not documents or len(documents) != len(vectors):
        raise ValueError("文档不能为空，且文档与向量数量必须一致")

    vector_size = len(vectors[0])
    _validate_vectors(vectors, vector_size)
    client = _get_client()
    write_batch_size = client.get_max_batch_size()
    try:
        client.delete_collection(name=settings.CHROMA_COLLECTION)
    except NotFoundError:
        # 首次构建时还没有旧集合。
        pass

    metadata = {
        "model": settings.EMBEDDING_MODEL,
        "base_url": settings.EMBEDDING_BASE_URL.rstrip("/"),
        "vector_size": vector_size,
        "ready": False,
    }
    collection = client.create_collection(
        name=settings.CHROMA_COLLECTION,
        embedding_function=None,
        configuration={"hnsw": {"space": "cosine"}},
        metadata=metadata,
    )
    for start in range(0, len(documents), write_batch_size):
        end = start + write_batch_size
        batch = documents[start:end]
        # 同一位置的编号、文本、元数据与向量对应同一条文档。
        collection.add(
            ids=[item["id"] for item in batch],
            documents=[item["text"] for item in batch],
            metadatas=[item["metadata"] for item in batch],
            embeddings=vectors[start:end],
        )

    if collection.count() != len(documents):
        raise ValueError("Chroma 写入条数不一致，请重建索引")
    metadata["ready"] = True
    collection.modify(metadata=metadata)
    return len(documents)
```

重建前先停止使用该集合的后端，每次只运行一个重建进程。重建会用当前的商品和评价替换原集合，已从数据库删除的记录也会从索引中移除。

### 3.3 在 `embedding_service.py` 中按响应位置装配向量

构建集合时，一批文本和对应向量必须成对写入。在 `backend/app/services/embedding_service.py` 的 `embed_texts()` 中，从注释行 `# items = sorted(...)` 替换到 `vectors = [item.embedding for item in response.data]`。保留后面的向量维度检查。

```python
    # 「新增」按响应标注的位置恢复输入顺序，拒绝漏回和重复位置。
    items = sorted(response.data, key=lambda item: item.index)
    if [item.index for item in items] != list(range(len(texts))):
        raise ValueError("向量服务返回的数量或位置不正确")
    vectors = [item.embedding for item in items]
```

### 3.4 在 `semantic_service.py` 中读取 MySQL、生成向量并运行建库

写入函数和向量服务都准备好后，打开 `backend/app/services/semantic_service.py`。用下面的代码替换文件开头到 `DETAIL_SQL` 定义之前的内容，保留 `DETAIL_SQL` 及其后的代码。`rebuild_index()` 从 MySQL 读取商品和评价，分批生成向量，再调用 `replace_documents()` 写入 Chroma。

```python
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
        products = db.execute(
            text("SELECT id, name, category, description FROM products ORDER BY id")
        ).mappings().all()
        reviews = db.execute(
            text(
                "SELECT r.id, r.product_id, p.name, r.content "
                "FROM reviews AS r JOIN products AS p ON p.id = r.product_id "
                "ORDER BY r.id"
            )
        ).mappings().all()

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
```

**运行建库命令**

停止后端后，在 `backend` 目录运行以下命令，核对 Chroma 的写入条数：

```powershell
python -c "from app.services import semantic_service; print(semantic_service.rebuild_index())"
```

输出应等于参与索引的商品数加评价数，默认目录 `backend/data/chroma` 中会出现持久化文件。旧的 `semantic_index.json` 可以留在原处。重新构建同一份数据时，文档数量应保持一致。

## 4. 查询 Chroma 并回查 MySQL

### 4.1 回到 `chroma_store.py` 打开刚写入的集合

在 `chroma_store.py` 末尾添加查询结果类型 `SearchHit` 和 `open_collection()`。查询打开刚才写入磁盘的集合，找到候选后只向业务层交回编号和相似度。

```python
class SearchHit(TypedDict):
    """供业务层回查的编号和相似度。"""

    id: int
    score: float


def open_collection() -> chromadb.Collection:
    """读取已建好的集合并校验向量模型配置。"""
    try:
        collection = _get_client().get_collection(
            name=settings.CHROMA_COLLECTION,
            embedding_function=None,
        )
    except NotFoundError as exc:
        raise ValueError("Chroma 索引不存在，请先重建索引") from exc

    metadata = collection.metadata or {}
    if metadata.get("ready") is not True:
        raise ValueError("Chroma 索引尚未构建完成，请重建索引")
    # 模型或距离配置变更后，需要重建索引。
    if (
        metadata.get("model") != settings.EMBEDDING_MODEL
        or metadata.get("base_url") != settings.EMBEDDING_BASE_URL.rstrip("/")
        or collection.configuration["hnsw"]["space"] != "cosine"
    ):
        raise ValueError("向量模型或索引配置已变更，请重建索引")
    return collection
```

### 4.2 在同一文件中按类型和商品筛选近邻

在 `chroma_store.py` 末尾添加 `search()`。Chroma 的 `query()` 同时接收问题向量和 `where`。它按每条文档的元数据筛选，在符合条件的文档里找最相近的向量。当 `kind="review"` 且 `product_ids=[1]` 时，`where` 只保留商品 1 的评价。若命中 `review:28`，函数从它的元数据取出 `business_id=28`，交给后端回查 MySQL。

```python
def search(
    collection: chromadb.Collection, vector: list[float], kind: str, top_k: int,
    product_ids: list[int] | None = None,
) -> list[SearchHit]:
    """按类型和商品范围检索候选，返回业务编号与相似度。"""
    # 空范围代表没有允许检索的商品。
    if product_ids == []:
        return []
    vector_size = (collection.metadata or {}).get("vector_size")
    if type(vector_size) is not int:
        raise ValueError("Chroma 索引缺少向量维度，请重建索引")
    _validate_vectors([vector], vector_size)

    where: Where = {"doc_type": kind}
    if product_ids is not None:
        where = {
            "$and": [
                where,
                {"product_id": {"$in": product_ids}},
            ]
        }
    result = collection.query(
        query_embeddings=[vector],
        where=where,
        n_results=top_k,
        include=["metadatas", "distances"],
    )

    metadatas = result["metadatas"]
    distances = result["distances"]
    if metadatas is None or distances is None:
        raise ValueError("Chroma 候选缺少元数据或距离，请重建索引")
    hits: list[SearchHit] = []
    # 本次只有一个问题向量，候选都在第 0 组中。
    for metadata, distance in zip(metadatas[0], distances[0], strict=True):
        business_id = metadata.get("business_id") if metadata else None
        if type(business_id) is not int:
            raise ValueError("Chroma 候选缺少有效的业务编号，请重建索引")
        hits.append({"id": business_id, "score": 1.0 - distance})
    return hits
```

`product_ids=None` 表示只按文档类型筛选。传入编号列表时，`$and` 要求候选同时满足类型和商品范围。Chroma 按距离从小到大返回候选。在本节配置的余弦度量下，`1 - distance` 转成越大越相近的分数，供原页面展示。[集合距离配置（英文）](https://docs.trychroma.com/docs/collections/configure) · [查询结果与过滤（英文）](https://docs.trychroma.com/docs/querying-collections/query-and-get)

### 4.3 回到 `semantic_service.py` 接入查询和回查

在 `backend/app/services/semantic_service.py` 中，紧接 `rebuild_index()`、在 `DETAIL_SQL` 之前定义 `search_ids()`。建库时送给百炼的是商品和评价文本。查询时只把用户的问题转成一个向量，再传入商品范围取候选编号。

```python
def search_ids(
    question: str, kind: str, product_ids: list[int] | None = None,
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
```

保留 `DETAIL_SQL` 中的参数化回查 SQL。在同一文件中，将 `search_records()` 的函数签名至 `hits = ...` 这一行替换为下面的代码，后面的空结果判断、数据库回查和排序保持原样：

```python
def search_records(
    question: str, kind: str, product_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """回查候选的当前业务记录，保留相似度顺序。"""
    if query_engine is None:
        raise ValueError("请先配置 QUERY_DATABASE_URL")
    hits = search_ids(question, kind, product_ids)
```

LangGraph 仍然通过 `semantic_service.search_records(question, kind)` 按类型检索，SSE 继续返回原来的表格结构。本节在终端传入 `product_ids`，单独核对按商品过滤的效果。

### 4.4 在新进程查询商品

在前面构建索引的同一目录运行 `python`，逐行执行以下代码：

```python
from pprint import pprint

from app.services import semantic_service

pprint(semantic_service.search_records("支持降噪的蓝牙耳机", "product"))
```

检查候选里能否找到「静音蓝牙耳机」，以及商品描述是否提到支持降噪。这个 Python 进程能直接检索，说明上一个进程写入的集合可从磁盘打开。

### 4.5 在指定商品范围内查评价

先在数据库客户端核对「轻云运动跑鞋」的 `products.id`。课程种子数据中的编号是 `1`，如果本地数据不同，使用实际查到的编号。在刚才的 Python 终端执行：

```python
rows = semantic_service.search_records("鞋子尺码偏大", "review", product_ids=[1])
pprint(rows)
{row["product_id"] for row in rows}

semantic_service.search_records("鞋子尺码偏大", "review", product_ids=[])
```

使用课程种子数据时，编号集合应为 `{1}`。检查原文是否有提到尺码偏大的评价。同一商品的其他评价也可能进入 Top K。传空列表时，应得到 `[]`。核对后用 `exit()` 退出 Python，再启动后端。

## 5. 回归对话与检查索引

### 5.1 从对话页回归

沿用第 14 节的启动方式。登录后进入对话页，在新对话中分别发送下面的问题，避免上一轮结果影响选路。

| 输入 | 核对结果 |
| --- | --- |
| 「有哪些支持降噪的蓝牙耳机？」 | 商品语义检索，候选中能找到描述含「支持降噪」的商品 |
| 「哪些评价提到鞋子尺码偏大？」 | 评价语义检索，检查评价原文、所属商品和相似度 |
| 「不足五十块的商品」 | SQL 查询，表格价格低于 50，过程区仍显示 SQL 进度 |

模型选路和语义排序可能随模型、数据及索引变化。先按页面进度确认选中的分支，再用原文核对候选。

### 5.2 跑通后回看数据与索引检查

| 经过哪一步 | 评价 28 的数据示例 |
| --- | --- |
| 写入 Chroma 时组装 `IndexDocument` | `id` 是 `"review:28"`，`text` 是检索用的文本，`metadata` 是 `{"doc_type": "review", "product_id": 1, "business_id": 28}` |
| Chroma 命中后组装 `SearchHit` | `{"id": 28, "score": 0.86}`（分数为示例），整数 `28` 用于回查 MySQL |

两个 `TypedDict` 分别标明写入文档和查询结果需要的字段。`Metadata` 是 Chroma 提供的字典类型。文档的元数据记录它属于哪类、归哪个商品、对应哪条数据库记录。集合的元数据则记录索引状态和向量来源，其中 `"vector_size"` 保存建库时的向量长度，供查询时核对。

- **构建状态。** 假设要写 66 条，写到第 30 条时进程中断，集合的 `ready` 仍为 `False`。全部写完并核对条数后才会改成 `True`。集合缺少元数据时，`or {}` 给出空字典，查询同样会提示重建。向量生成或校验在删除旧集合前失败时，旧集合仍可读取。
- **向量和距离配置。** 两个模型都输出 1024 维向量，也可能用不同的方式表示文本。打开集合时核对建库记录的模型名和服务地址，比较地址时忽略末尾的斜杠。代码也核对实际距离度量是 `cosine`，查询才能用 `1 - distance` 得到余弦相似度。
- **客户端复用。** `@lru_cache` 复用当前进程中的客户端。`Lock()` 让同时首次访问的线程依次进入获取客户端的代码，后进入的线程直接取缓存。拿到客户端后释放锁，查询可以并发执行。

下一节会用实际执行的 SQL 和返回字段识别评价明细。

## 本节代码下载

本节结束代码为[第 15 节视频带敲版（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-15-video-end)。在 Release 页面的 `Assets → Source code (zip)` 下载完整项目。
