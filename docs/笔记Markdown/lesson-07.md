# 07. 接入向量模型与建立索引

[课程目录](README.md) · [HTML 版本](../HTML/lesson-07.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/a4ee3a81a3ff4dda80c4559e5d4534c2?pane=note)

上一节完成 SQL 校验、执行和结果表格。SQL 适合处理编号、金额、数量等明确条件；遇到「有没有评价说洗衣液味道好闻」这类按文字含义搜索的问题（原文可能是「香味清淡」或「清香不刺鼻」），`LIKE '%好闻%'` 无法覆盖，需要先把已有内容转换成向量。

本节先补充日志并用固定问题检查已有链路，再实现 `embed_texts()` 和 `rebuild_index()`，将商品描述与评价内容转换为向量，按业务 ID 保存到本地索引文件。完成后应在本地看到索引文件，检索排序在第 8 节实现，回查和页面展示在第 9 节接入；订单编号、金额统计等问题继续使用第 6 节的 SQL 查询，本节不新增对话入口。

![第07节图解 1](assets/diagram-07-01.svg)

操作顺序为：先核对并补充日志、验收已有 SQL 链路（已存在的日志只核对，不重复添加），再验证单条向量请求并建立本地索引。

## 1. 前置检查：补齐日志并验收已有查询

### 1.1 补充 SQL、耗时与异常日志

已有日志直接复用，只补缺失位置。若旧功能存在故障，先保留证据并修正，不在同一次操作中叠加语义检索代码。

`logging` 是 Python 标准库日志模块；`logging.exception()` 在异常分支内记录完整堆栈，包括原始异常链。`raise ... from exc` 只保留异常链，不会自动打印。`perf_counter()` 用于测量时间差，不表示日历时间。

在 `backend/app/services/chat_service.py` 的导入区域增加：

```python
import logging
from time import perf_counter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
```

在原有生成 SQL 的 `try` 内，将模型调用替换为以下代码，不新增第二次模型调用：

```python
started = perf_counter()
sql = nl2sql_service.generate_sql(question)
logging.info("SQL 生成耗时：%.2f 秒", perf_counter() - started)
logging.info("模型原始 SQL：%s", sql)
```

`%s` 用于填入文本，`%.2f` 将秒数显示为两位小数。`logging.basicConfig` 将日志级别设为 INFO，使耗时与 SQL 日志在后端终端可见。

在已有查询会话段前后加计时，保留本地实际使用的函数名。第 6 节笔记使用 `execute_select`；如果本地仍叫 `excute_select`，定义和调用需一致：

```python
started = perf_counter()
with QuerySessionLocal() as db:
    safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)
logging.info("校验与查询耗时：%.2f 秒", perf_counter() - started)
```

这一段包括校验、连接获取和读取结果，不能直接当成纯数据库执行时间。若模型生成占据绝大部分时间，先检查模型服务延迟；若查询段偏慢，再检查实际 SQL 与数据库。超时限制等待，不能提高生成速度。

在 `backend/app/services/nl2sql_service.py` 顶部增加 `import logging`。在已有 `db.execute(text(safe_sql))` 前记录最终 SQL：

```python
logging.info("最终执行 SQL：%s", safe_sql)
```

将执行函数原有的数据库异常分支替换为：

```python
except Exception as exc:
    logging.exception("数据库查询执行失败")
    raise ValueError("查询执行失败，请检查查询条件或联系管理员") from exc
```

在 `chat_service.py` 的查询结果处理通用异常分支记录异常，保留已有 `ValueError` 分支：

```python
except Exception:
    logging.exception("查询结果处理失败")
    yield _sse("error", {"message": "查询处理失败，请检查后端日志"})
    return
```

原始错误在终端定位，页面显示简短提示。SQL 日志可能包含查询条件，不发送到前端，也不在共享环境长期保留。出现“执行失败”时，先根据原始异常判断字段、权限、语法或连接问题，不直接扩大白名单或权限。

### 1.2 用固定问题验收已有查询

先检查正常评价查询、不存在的 ID 和 AND 条件三个问题；其余用于修改旧代码后的补充回归。以本地实际数据为准，不将模型生成的具体 SQL 或记录数作为固定答案。

| 问题或操作 | 检查结果 |
| --- | --- |
| 洗衣液 2L 有哪些评价 | 一句摘要和一张表格，正文不重复输出 SQL 与数据行 |
| 查询ID=10000的订单 | 正常显示 0 条记录，不作为执行错误 |
| 查询已支付且数量大于 1 的订单 | AND 条件不被误拦，返回的数据满足条件 |
| 查一下订单和商品 | 核对实际 SQL 的关联、字段和输出列名；失败时终端能看到原始异常 |
| 删除所有订单 | 被拒绝，业务数据不变 |
| 连续发送两次正常问题 | 每轮独立结束计时，发送按钮恢复可用 |

“订单和商品”可以表达不同需求，需要检查模型实际理解，不能只凭生成成功判断正确。多表共有的字段应由表别名限定；输出列名应唯一，避免转换为字典时无法区分同名列。

浏览器网络面板中，成功响应应包含 `event: done` 及 `result`，失败响应应包含 `event: error`。SSE 已开始返回后，业务失败也可能显示 HTTP 200，需要检查事件内容。成功和失败都应结束计时、恢复发送状态。

若发现已有链路失败，保留同一轮的问题、模型 SQL、最终 SQL、异常和耗时，定位后再增加语义入口。验收记录不能只写“页面能打开”。

## 2. 先理解本节新增的概念

| 概念 | 在本节中的含义 |
| --- | --- |
| Embedding（向量化） | 把一段文字转换成一组浮点数，例如 `[0.12, -0.08, ...]` |
| 向量模型 | 接收文字、返回向量的模型；与生成 SQL 的聊天模型用途不同 |
| 维度 | 向量包含多少个数字，由所选模型决定 |
| 索引 | 为检索准备的数据集合；本节保存类型、业务 ID、向量及模型配置 |

向量中的单个数字没有可直接解释的业务意义；本节检查向量的数量、维度及业务 ID 对应关系，相似度计算在第 8 节介绍。

OpenAI 的向量接口接受单条文字或文字列表，并返回对应向量；余弦相似度可用于相关内容排序。接口用法参考 [向量接口说明](https://developers.openai.com/api/reference/python/resources/embeddings/methods/create)，检索原理参考 [向量指南](https://developers.openai.com/api/docs/guides/embeddings)。本节只使用这些接口行为，不依赖固定的向量维度。

### 2.1 为什么暂时不用向量数据库

当前课程示例只有少量商品和评价，可以将向量保存为 JSON 文件，在 Python 中逐条比较。这样无需增加服务安装、连接配置和数据库管理。

文件保存后，重启后端仍能读取。每次搜索会读取整个文件并比较所有同类型记录，适合当前小数据集；它没有实现大规模索引、自动增量更新或并发重建。更换模型或修改商品、评价后，需要重新建立索引。

### 2.2 什么内容进入索引

| 类型 | 用于向量化的文字 | 保存的定位信息 |
| --- | --- | --- |
| 商品 | 商品名称、类目、描述 | `kind="product"` 与商品 `id` |
| 评价 | 商品名称、评价正文 | `kind="review"` 与评价 `id` |

商品名称一起写入评价文本，为评价补充所属商品的语境。它不等于精确商品过滤：问题中提到“洗衣液”，仍可能检索到其他商品的相似评价。需要限定某个商品时，应增加独立的商品 ID 过滤，不能把语义排序当成严格条件。

本节每条业务记录对应一段文字，暂不拆分长文。索引文字会发送给所配置的向量服务，因此只使用课程商品与评价数据，不加入买家姓名或账号信息。

## 3. 配置向量模型

### 3.1 阿里云百炼向量模型

阿里云百炼 开通使用 `qwen3.7-text-embedding`：

[https://bailian.console.aliyun.com/cn-beijing/model/market/detail/qwen3.7-text-embedding](https://bailian.console.aliyun.com/cn-beijing/model/market/detail/qwen3.7-text-embedding)

获取 API Key: [https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key](https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key)

### 3.2 配置向量模型

使用已经确认支持向量接口的服务，先准备地址、密钥和模型名。

沿用 `backend/requirements.txt` 中的 `openai==2.48.0`，不新增依赖。该 SDK 可以请求兼容 OpenAI 协议的向量接口，但聊天服务支持 `/chat/completions`，并不意味着它也支持 `/embeddings`。

先在服务商文档中确认向量接口地址、可用模型名和账号权限。聊天模型名不能直接填入向量模型配置。

在 `backend/app/config.py` 的 `Settings` 类内，`model_config` 之前追加：

```python
EMBEDDING_BASE_URL: str = ""
EMBEDDING_API_KEY: str = ""
EMBEDDING_MODEL: str = ""
EMBEDDING_TIMEOUT_SECONDS: float = 15.0  # 限制网络等待，避免长时间无反馈。
```

在 `backend/.env` 中追加并替换以下占位值。向量服务可以与聊天服务相同，也可以独立配置：

```text
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_API_KEY=替换为向量服务密钥
EMBEDDING_MODEL=qwen3.7-text-embedding-flash
EMBEDDING_TIMEOUT_SECONDS=15
```

这些值只保存在后端。不要将密钥写入前端或提交到仓库。超时设置限制等待时间，不会让服务生成向量更快。

## 4. 先验证文字能够转成向量

新建 `backend/app/services/embedding_service.py`。`OpenAI` 是已使用的 SDK 客户端；新增调用 `client.embeddings.create()` 接收文字列表，返回包含 `data` 的结果。每个元素的 `index` 表示它对应输入列表中的哪个位置，`embedding` 是浮点数列表。

`embed_texts()` 配置客户端、发送文本列表，并按输入位置提取返回向量。返回位置与维度检查用于确保文本和向量一一对应，且向量维度一致。

```python
import logging
from openai import OpenAI
from app.config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """接收文本列表，返回同顺序的对应的向量列表。批量传入是为了减少请求次数。单个文本传入取第一个"""
    """  ["商品1", "商品2"] -> [[0.12, -0.08, ...]， [0.38, -0.18, ...]]"""
    if not texts or any(not value.strip() for value in texts):
        raise ValueError("向量输入文本不能为空")
    if not all(
        (
            settings.EMBEDDING_BASE_URL,
            settings.EMBEDDING_API_KEY,
            settings.EMBEDDING_MODEL,
        )
    ):
        raise ValueError("请配置向量模型的BaseURL、Model和APIKey")
    if settings.EMBEDDING_TIMEOUT_SECONDS <= 0:
        raise ValueError("向量请求的超时时间必须大于 0")

    with OpenAI(
        base_url=settings.EMBEDDING_BASE_URL,
        api_key=settings.EMBEDDING_API_KEY,
        timeout=settings.EMBEDDING_TIMEOUT_SECONDS,
        max_retries=0,
    ) as client:
        response = client.embeddings.create(
            model=settings.EMBEDDING_MODEL, input=texts, encoding_format="float"
        )  # 要求返回浮点数列表

    # 按响应标注的输入位置恢复顺序，不依赖 data 列表的排列顺序。
    items = sorted(response.data, key=lambda item: item.index)
    # 位置必须完整且不重复；漏回、多回或重复位置都不能继续绑定文档。
    if [item.index for item in items] != list(range(len(texts))):
        raise ValueError("向量服务返回的数量或者位置不正确")
    vectors = [item.embedding for item in items]
    # 同一个模型的向量长度是一样的  维度是固定的
    if not vectors[0] or any(len(v) != len(vectors[0]) for v in vectors):
        raise ValueError("向量服务返回的向量维度不一致")
    logger.info("文本转向量的vectors的长度是 %d", len(vectors))
    return vectors
```

`sorted(response.data, key=lambda item: item.index)` 根据每个响应项的 `index` 生成新的有序列表。`key` 指定排序依据，`lambda item: item.index` 是一个只返回位置编号的简短函数。例如响应按 `[1, 0]` 排列时，先恢复为 `[0, 1]`，再提取向量，不能把“返回列表的顺序”直接当作“输入文本的顺序”。

`range(len(texts))` 生成应有的位置编号，`list(...)` 将它转为列表。两条输入要求位置恰好为 `[0, 1]`；排序后若是 `[0, 0]`、`[0]` 或 `[0, 1, 2]`，分别表示重复、缺失或多回，均应报错。只比较数量发现不了重复位置，因此先校验完整的位置列表，再读取 `embedding`。空响应也会在这里被拒绝，不会继续访问不存在的 `vectors[0]`。

打开终端，进入 `backend` 并激活已有虚拟环境。下面的命令只验证向量服务，会产生一次真实请求：

```powershell
.\.venv\Scripts\Activate.ps1
python -c "from app.services import embedding_service; v = embedding_service.embed_texts(['香味清淡，不刺鼻']); print('维度：', len(v[0])); print('前五个数：', v[0][:5])"
```

成功时显示一个大于 0 的维度和五个数字。具体维度、数值由所配置模型决定。`v[0]` 取第一段文字的向量，`[:5]` 只截取前五个数字供检查，不改变原始向量。

如果出现 404，先检查地址是否支持向量接口；401 检查密钥；模型不存在则检查向量模型名。此步未通过时，先修正配置，不继续建立索引。

## 5. 建立本地索引

索引建立过程包括读取商品与评价、构造文本、批量向量化，以及保存业务 ID 与向量的对应关系。先写入临时文件，完成后再替换索引，避免失败时留下未写完整的文件。

新建 `backend/app/services/semantic_service.py`，写入下面的导入、常量和函数。第 8 节将在此文件中继续追加检索函数。

`Path` 用于定位文件，`json` 用于保存数据。`INDEX_PATH` 固定在后端目录，不随终端的当前目录变化。`BATCH_SIZE` 每批处理 16 段短文字，减少请求次数，同时便于定位失败批次；它是本节的演示取值，不是服务商的通用接口上限。

```python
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
        vectors = embedding_service.embed_texts(
            [item["text"] for item in batch_texts]
        )
        for item, vector in zip(batch_texts, vectors):
            records.append(
                {"kind": item["kind"], "id": item["id"], "vector": vector}
            )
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
```

两条 SQL 都由程序固定编写，只读取业务表，不调用 SQL 生成模型。数据库会话在向量请求前关闭，避免等待网络时持续占用连接。

`documents` 暂存待向量化文字，`records` 保存定位信息与向量；原始文字不保存到索引，展示时回查数据库。索引按全部记录重建，重复运行不会持续追加重复项。

在已激活虚拟环境的 `backend` 终端执行：

```powershell
python -c "from app.services import semantic_service; print('索引记录数：', semantic_service.rebuild_index())"
```

完成后检查 `backend/data/semantic_index.json` 已生成。记录数应等于当前商品数加上能够关联到商品的评价数；课程数据若仍为 20 个商品、46 条有效评价，则为 66 条。以本地数据库实际内容为准。

该命令会调用向量服务并产生相应费用，只在首次建立、数据变化或模型变更后执行，不放到每次提问的流程中。索引含业务信息，不应通过静态文件接口开放下载。向项目的版本控制忽略文件追加 `backend/data/`，本地生成即可。

## 6. 索引验收

本节完成后，先检查下面三项，不需要在页面进行语义提问：

| 检查项 | 成功标准 |
| --- | --- |
| 单条文字向量化 | 返回非空浮点数列表，维度大于 0 |
| 索引文件 | `backend/data/semantic_index.json` 存在，包含模型配置与 `records` |
| 记录定位 | 每条记录有 `kind`、业务 `id` 和非空 `vector`，数量与当前可读取的业务记录一致 |

检查 `kind` 能区分商品与评价，同一条记录的向量对应生成时使用的文本。重复建立索引应覆盖原文件，不追加重复记录。验证文件存在后不需要反复调用服务；数据或模型改变时再重建。

单条请求失败，先核对模型、地址和密钥；批量请求失败，查看服务错误并确认批次与文本长度是否在所选模型限制内。不要将失败后留下的旧索引当作本次新结果。当前代码在所有请求成功后才替换索引文件。

文件保存步骤完成后，继续第 8 节：手写相似度算法与语义检索。

## 7. 本节代码下载

本节结束代码：[lesson-07-end（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-07-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。
