# 09. 数据库回查与语义检索展示

[课程目录](README.md) · [HTML 版本](../HTML/lesson-09.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/ba22ae7d88974cee9795f656ccdc9770?pane=note)

上一节完成余弦相似度算法和 `search_ids()`，终端已能返回商品或评价候选的 ID 与分数。本节先按这些 ID 回查 MySQL 原始记录，再接入现有对话页面。

开始前确认第 8 节的算法与检索验收通过，`semantic_service.py` 中保留 `TOP_K`、`search_ids()` 和第 7 节的数据库导入；第 6 节的表格、`done.result` 处理及计时收尾也应可用。

![第09节图解 1](assets/diagram-09-01.svg)

本节新增 `search_records()` 和对话入口分支，复用已有的候选检索算法与表格组件。

## 1. 回查数据库记录

`DETAIL_SQL` 定义商品和评价的回查语句。`search_records()` 按候选 ID 读取原始记录，再恢复相似度顺序并添加展示分数。

先在 `backend/app/services/semantic_service.py` 导入区域，将已有的 `from sqlalchemy import text` 改为：

```python
from sqlalchemy import bindparam, text
```

再在文件末尾追加查询配置和 `search_records()`，保留第 8 节的算法与检索函数。本节新增的 `bindparam("ids", expanding=True)` 用于列表参数：SQLAlchemy 根据 ID 数量生成对应占位符，将列表安全绑定给 `IN`。它不是用字符串拼接 ID 或表名。

商品和评价各有一条固定 SQL，通过已检查的 `kind` 选择。

```python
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


def search_records(question: str, kind: str) -> list[dict]:
    """检索候选 ID，回查原始记录，按相似度顺序返回展示数据。"""
    # 未配置只读连接时无法回查原文，先提示配置，避免继续检索。
    if query_engine is None:
        raise ValueError("请先配置 QUERY_DATABASE_URL")
    hits = search_ids(question, kind)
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
```

记录删除后，旧索引仍可能命中它，回查时跳过不存在的 ID；此时可能少于五条。内容编辑后，展示的是新原文，排序仍依据旧向量，所以应在业务数据变化后重建索引。

终端执行下面的命令，检查原文与问题是否接近：

```powershell
python -c "from app.services import semantic_service; print(semantic_service.search_records('香味清淡、不刺鼻的评价', 'review'))"
```

商品价格是 `Decimal`，终端可能显示 `Decimal('39.90')`，这是数据库金额类型的正常表示。回查函数保留该类型，本节接入页面时再沿用第 6 节的 `_json_value` 转换。

### 1.1 先在终端核对回查结果

商品、评价各调用一次 `search_records()`，确认返回原始字段和 `similarity`，且相似度从高到低。没有候选时返回空列表；旧索引命中的记录已删除时跳过该 ID，可能不足五条。

```powershell
python -c "from app.services import semantic_service; print(semantic_service.search_records('适合日常清洁的商品', 'product'))"
```

原文与问题是否相关需要实际检查；相似度不保证严格满足商品名称等精确条件。先核对终端结果，再接入页面，避免混淆检索错误与展示错误。

## 2. 接入现有对话页面

本节暂时用 `商品语义：`、`评价语义：` 两个前缀明确选择检索入口，先验证语义检索、数据库回查和页面展示是否能够正常配合。

大模型能够理解问题的含义，但当前聊天流程只让模型生成 SQL，还没有接入“选择 SQL 查询还是语义检索”的查询路由。例如，“香味清淡、不刺鼻的评价”可能被转成关键词 `LIKE` 查询，仍然无法匹配所有近义表达。理解问题与调用合适的检索函数，需要在程序流程中衔接起来。

这里的前缀是程序识别的临时入口标记，匹配后会被移除，只有后面的实际问题会传给向量服务。第 10 节接入查询路由后，先用规则自动选择检索对象和查询方式，用户便可以直接输入自然语言，无需填写这些前缀；需要更复杂的意图识别时，也可以接入模型判断。当前输入方式如下：

| 输入形式 | 处理方式 |
| --- | --- |
| `商品语义：适合日常清洁的商品` | 仅检索商品 |
| `评价语义：香味清淡、不刺鼻的评价` | 仅检索评价 |
| `查询订单 id = 19` | 保留原来的 SQL 流程 |

两个语义前缀均支持全角冒号 `：` 和半角冒号 `:`，避免因输入法不同而误入 SQL 流程。

### 2.1 后端增加独立分支

对话服务根据前缀选择检索类型，调用 `semantic_service.search_records()`，再通过已有的 JSON 转换和 SSE 格式返回结果。语义分支结束后立即返回，避免继续生成 SQL。

在 `backend/app/services/chat_service.py` 导入区域添加模块导入；已有 `semantic_service` 时保留原来的导入，不重复添加：

```python
# 通过模块访问检索函数与数量上限。
from app.services import semantic_service
```

这里导入的是 `semantic_service` 模块。调用函数写 `semantic_service.search_records(...)`，读取常量写 `semantic_service.TOP_K`，这样可以直接看出它们来自哪个服务模块。后续跨服务模块调用也沿用“模块名.函数名”的形式。

失败分支需要记录堆栈。在导入区域补充 `import logging`，并在模块级创建 `logger`；已经存在时不重复添加：

```python
import logging

logger = logging.getLogger(__name__)
```

`stream_chat()` 的修改分为三处：

| 位置 | 修改方式 |
| --- | --- |
| 导入区域 | 导入 `semantic_service` 模块；已有的日志导入和 `logger` 保留 |
| 原有空问题检查 | 在发送 `error` 后补上 `return`；已有时不重复添加 |
| 空问题检查与原有 SQL 状态事件之间 | 插入完整的语义分支，从 `semantic_kind = None` 到分支末尾的 `return` 都是新增代码 |

原来的 SQL 生成、校验、执行及结果发送代码继续保留。新增分支复用 `_sse()`、`_json_value()` 和事件格式，但分支内部的代码需要整体新增。

下面展示修改后的函数开头，标出了新增代码的起止位置。最后一条 `yield` 是原有的 SQL 状态事件，作为插入位置的下边界；它之后的 SQL 流程保持原样。空问题分支必须补上 `return`，否则发送错误后仍会继续调用大模型。

该分支使用已有的 `status`、`token`、`done`、`error` 事件。`done.result` 保持表格需要的结构；`sql` 为空字符串，用于隐藏 SQL 折叠区；`truncated=False`，展示数量上限由摘要说明。

```python
def stream_chat(
    question: str, user_id: int | None = None
) -> Generator[str, None, None]:
    """SSE对话  按协议下发一次对话事件"""
    # 原有空问题检查；发送错误后结束，避免继续调用模型。
    if not question.strip():
        yield _sse("error", {"message": "对话内容不能为空"})
        return  # 补充这一行；已有时保留即可。

    # 新增语义分支开始。
    # 识别入口前缀：命中哪一类就记下类型，并把前缀从问题中去掉。
    semantic_kind = None
    for prefix, kind in (
        ("商品语义：", "product"),
        ("商品语义:", "product"),
        ("评价语义：", "review"),
        ("评价语义:", "review"),
    ):
        # 只匹配问题开头的语义前缀，命中后记录类型并提取待检索文字。
        if question.strip().startswith(prefix):
            semantic_kind = kind
            # 去掉前缀本身，剩余文字才是要检索的问题。
            question = question.strip()[len(prefix):].strip()
            break
    # 命中语义入口后执行检索并结束本轮；未命中时继续下面的 SQL 流程。
    if semantic_kind is not None:
        yield _sse("status", {"message": "正在检索相近内容"})
        try:
            rows = semantic_service.search_records(question, semantic_kind)  # 检索与回查一步完成。
            # 将金额、日期转换为可序列化的值，再构造可发送的 JSON 对象。
            result_payload = {
                "sql": "",  # 语义检索没有生成 SQL，置空字符串，前端据此隐藏 SQL 折叠区。
                "columns": list(rows[0]) if rows else [],
                "rows": json.loads(json.dumps(rows, ensure_ascii=False, default=_json_value)),
                "truncated": False,  # 不是 SQL 行数截断，不触发截断提示。
            }
            # 在 try 内提前序列化，序列化异常也能进入下面的错误处理。
            done_event = _sse("done", {"result": result_payload})
        except ValueError as exc:
            # 输入或索引校验失败：信息已面向用户，直接展示。
            yield _sse("error", {"message": str(exc)})
            return
        except Exception:
            logger.exception("语义检索失败")  # 在终端记录完整堆栈。
            yield _sse("error", {"message": "语义检索失败，请检查后端日志和索引配置"})
            return
        # 摘要只说明命中数量与展示上限，具体内容看表格。
        yield _sse("token", {"content": f"找到 {len(rows)} 条相近候选（最多展示 {semantic_service.TOP_K} 条），请结合原文判断。"})
        yield done_event
        return  # 语义检索结束，不再进入下面的 SQL 生成流程。
    # 新增语义分支结束。

    # 原有 SQL 流程从这里继续，下面的生成、校验和执行代码保留。
    yield _sse("status", {"message": "已经收到问题，准备生成查询语句..."})
```

不要再将 SQL 和每行字段拼成长文本逐段输出。摘要只发送一次，结构化数据只放在 `done.result` 中，避免正文和表格重复。

### 2.2 前端只补两个展示位置

在现有表格组件中补充相似度列标题，并根据结果是否包含 SQL 控制折叠区域的显示。

沿用第 6 节 `frontend/src/components/QueryResult.vue`。在 `COLUMN_LABELS` 内追加：

```javascript
similarity: '相似度',  // 语义检索结果里的相似度列，值来自 similarity 字段。
```

将原来的 SQL 折叠区域起始标签改为以下一行，其内部内容保留：

```html
<details v-if="result.sql" class="result-sql">
```

`v-if` 表示条件成立才显示。SQL 查询有 `result.sql` 时仍能展开 SQL；语义检索的空字符串不显示这一栏。

`Chat.vue` 沿用现有完成事件处理：`onDone` 保存结果，`onError` 保存错误，`onFinish` 统一结束计时并解除加载。先按第 7 节开头的固定问题验收这些行为，不需要再增加定时器或新页面。

## 3. 验收与排错

重启后端，先运行商品、评价各一个问题，再验证普通订单查询仍走 SQL 流程。其余项目作为补充检查。命中内容会因实际数据与向量模型变化，不把某个分数或某条 ID 写成固定答案。同一问题重复检索，分数可能有细微差异，比较时看排序。

| 输入或操作 | 应观察到的行为 |
| --- | --- |
| `商品语义：适合日常清洁的商品` | 商品表格最多五条，包含名称、描述和相似度 |
| `评价语义：香味清淡、不刺鼻的评价` | 评价表格展示原文、所属商品和相似度 |
| `商品语义:适合日常清洁的商品`、`评价语义:香味清淡、不刺鼻的评价` | 半角冒号同样进入对应语义检索，不调用聊天模型生成 SQL |
| `评价语义：` | 显示错误，结束计时，不调用向量接口 |
| `评价语义:` 或全空格问题 | 显示错误后结束，不继续调用向量接口或聊天模型 |
| 普通订单编号查询 | 继续走 SQL 查询，不受语义入口影响 |
| 重启后端后再检索 | 读取已存在索引，无需重新向量化全部记录 |
| 更改向量模型后检索 | 提示重建索引，不混用两个模型的向量 |

搜索通常只向向量服务发送当前问题，然后在本地排序并回查 MySQL；没有再次让聊天模型生成 SQL。不过网络等待仍可能存在，不能保证每次都在固定秒数内完成。

若排序不理想，先检查商品描述和评价是否有足够内容，再核对问题表述与模型配置。不要通过调整显示精度或自行设定阈值来宣称准确率提高。

| 问题 | 检查位置 |
| --- | --- |
| 向量请求报 404 或模型不存在 | `.env` 的向量地址与向量模型名，先执行第 7 节中第 4 部分的单条验证 |
| 索引不存在 | 返回第 7 节，在 `backend` 中执行 `rebuild_index()` |
| 向量维度不一致 | 确认没有更换模型或手改索引，重新建立索引 |
| 表格没有相似度中文标题 | 检查 `QueryResult.vue` 的 `COLUMN_LABELS` |
| 检索仍显示“查看执行 SQL” | 检查折叠区域是否加了 `v-if="result.sql"` |
| 返回的内容都不相关 | 当前是相近候选排序，没有相关性阈值；结合原文评估 |

本节实现的是检索与原始记录展示。根据候选内容生成自然语言回答、精确条件与语义条件组合，以及自动选择查询入口，留在后续内容中分别处理。

## 4. 本节代码下载

本节结束代码：[lesson-09-end（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-09-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。
