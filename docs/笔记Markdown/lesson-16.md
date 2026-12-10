# 16. SQL 有限修复与语义相关性核对

[课程目录](README.md) · [HTML 版本](../HTML/lesson-16.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/9563268debf24921970cd42717afbe96?pane=note)

上一节把语义检索迁到了本地 Chroma，实现了按商品范围检索并回查 MySQL 原文。现在 SQL 和语义两条查询路径都已跑通，但在真实提问中各有一处容易翻车：

1. **SQL 写错列名直接报错**：比如评价表的评分列叫 `rating`，模型偶尔会写成 `score`，MySQL 报未知列，整轮查询直接失败。
2. **语义检索搜歪了也会直接展示**：向量检索按相似度取 Top K，不保证每条候选都符合问题主题。例如搜「支持降噪的蓝牙耳机」时，只写静音按键的鼠标也会混进结果；搜「鞋子尺码偏大」时，说短裤尺码偏小的评价同样会进入候选。

**本节给这两条查询路径各自加一道质量把关：SQL 报未知列时让模型自动修一次；语义检索召回候选后，先由模型核对主题相关性，再把真正相关的结果展示到页面。**

沿用上一节的数据库、Chroma 集合、前端页面和 `chat_service.py`，本节不修改状态结构与图连线，也不修改前端文件。

---

## 1. SQL 写错列名时，让模型自动修一次

整体流程分 3 步：

```text
执行 SQL 报错 ─▶ 是「列名不存在」(错误码 1054)？ ─▶ 是：把错 SQL 退给模型修一次，再执行
                                              └─▶ 否：直接报错结束（不重试）
```

两次执行都走原来的 `execute_select()`，所以 SQL 白名单校验、行数上限、超时和只读连接全部自动生效。

### 1.1 在 `nl2sql_service.py` 里单独挑出「未知列」错误

平时 `execute_select()` 遇到任何数据库报错都统一抛出 `ValueError("SQL 执行失败，请重试")`，外层分不清到底是网络断了、权限不够，还是仅仅写错了列名。

MySQL 遇到「列名不存在」时，固定返回错误码 **1054**（PyMySQL 里的常量 `ER.BAD_FIELD_ERROR`）。专门定义一个 `UnknownColumnError` 异常，遇到 1054 就抛它，让外层能精准接住。

在 `backend/app/services/nl2sql_service.py` 的第三方依赖导入区添加：

```python
# 「新增」识别 MySQL 驱动返回的未知列错误码
from pymysql.constants import ER
from sqlalchemy.exc import DBAPIError
```

在 `execute_select()` 上方新增异常类：

```python
# 「新增」专门标记未知列错误，供查询节点单独捕获
class UnknownColumnError(ValueError):
    """MySQL 报未知列（错误码 1054）时抛出，供查询节点触发一次修复。"""
```

替换 `execute_select()` 中从外层 `try:` 到 `except Exception as exc:` 的整个异常处理块（下方的 `truncated` 和 `return` 保留）：

```python
    try:
        result = db.execute(text(safe_sql))
        try:
            rows = [dict(row) for row in result.mappings().fetchmany(effective_limit)]
        finally:
            result.close()
    # 「新增」识别 MySQL 1054 未知列错误，其余数据库错误仍按失败处理。
    except DBAPIError as exc:
        # SQLAlchemy 把底层 PyMySQL 异常放在 exc.orig，错误码在 args[0]；
        # getattr 在 exc.orig 为 None 时返回空元组，避免二次报错。
        error_args = getattr(exc.orig, "args", ())
        if error_args and error_args[0] == ER.BAD_FIELD_ERROR:
            # from exc 保留原始异常链，排查日志时能看到底层数据库报错。
            raise UnknownColumnError("SQL 引用了不存在的列") from exc
        raise ValueError("SQL 执行失败，请重试") from exc
    except Exception as exc:
        raise ValueError("SQL 执行失败，请重试") from exc
```

### 1.2 让 `generate_sql()` 支持传入出错的 SQL

不用再写一个新函数，直接给 `generate_sql()` 加一个可选参数 `failed_sql`：

- 第一次调用：`generate_sql(question)`，正常生成 SQL。
- 修复时调用：`generate_sql(question, failed_sql=sql)`，在提示词里补一句「上一条写错了列名，请修正」，把原问题和错 SQL 一起发给模型。

在 `backend/app/services/nl2sql_service.py` 中替换整个 `generate_sql()`：

```python
def generate_sql(question: str, failed_sql: str | None = None) -> str:  # 「新增」failed_sql
    """生成 SQL；传入出错的 SQL 时，让模型按原问题修正列名。"""
    prompt = f"{SYSTEM_PROMPT}\n当前日期：{date.today()}。"
    request = question
    # 「新增」修复模式：附上出错的 SQL，要求模型只修正列名。
    if failed_sql:
        prompt += (
            "\n上一条 SQL 引用了不存在的列。只修正查询所需的列引用，"
            "保留原问题的筛选条件和统计口径。"
        )
        request = f"原问题：{question}\n待修复的 SQL：\n{failed_sql}"

    sql = llm_service.complete_text(prompt, request)
    if sql == "UNSUPPORTED":
        raise ValueError("现有的业务表无法支持该查询，请修正查询对象和条件")
    return sql
```

### 1.3 在 SQL 节点里捕获异常并修复一次

在 `backend/app/agent/nodes.py` 的 `node_structured_query()` 中，替换原来的 `with QuerySessionLocal() as db:` 两行代码（末尾 `return` 保留）：

```python
    try:
        with QuerySessionLocal() as db:
            safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)
    # 「新增」报未知列时，先退出上面的 with 关闭旧会话，再修复并重新执行一次。
    except nl2sql_service.UnknownColumnError:
        get_stream_writer()("SQL 引用了不存在的列，正在修复")
        repaired_sql = nl2sql_service.generate_sql(state["question"], failed_sql=sql)
        with QuerySessionLocal() as db:
            safe_sql, rows, truncated = nl2sql_service.execute_select(db, repaired_sql)
```

如果修复后的 SQL 再次报错，异常会直接抛给外层 SSE 服务，返回错误提示，不会死循环重试。

### 1.4 故意喂一条错 SQL，验证修复是否生效

平时大模型大多能直接写对 `rating`，很难自然触发修复。这里在终端用 `patch.object(模块, "函数名", 替换函数)` 临时把 `generate_sql` 换成测试函数：

- 第一次调用时，故意返回写错列名 `r.score` 的 SQL；
- 触发修复后（收到 `failed_sql`），再调用真正的 `generate_sql` 让模型修正。

在 `backend` 目录运行 `python`，粘贴执行（退出 `with` 后会自动恢复原函数）：

```python
from unittest.mock import patch

from app.services import chat_service, nl2sql_service

bad_sql = "SELECT r.id AS review_id, r.score FROM reviews AS r WHERE r.product_id = 1"
origin_generate_sql = nl2sql_service.generate_sql


def fake_generate_sql(question: str, failed_sql: str | None = None) -> str:
    """第一次故意返回写错列名的 SQL，第二次走真实修复。"""
    if not failed_sql:
        return bad_sql
    return origin_generate_sql(question, failed_sql=failed_sql)


with patch.object(nl2sql_service, "generate_sql", fake_generate_sql):
    for event in chat_service.stream_chat("查询商品 ID 为 1 的评价编号和评分", []):
        print(event, end="")
```

核对终端输出：

1. `status` 事件里出现一次 `SQL 引用了不存在的列，正在修复`；
2. 最终 `done` 事件里的 `result.sql` 已把 `score` 修正为 `rating`，并正常查出数据。

---

## 2. 给语义检索加上主题相关性核对

Chroma 召回的候选最多只有 `TOP_K`（5）条，不必逐条调用 5 次模型。把这几条候选一次性打包发给模型，让它返回真正符合问题主题的编号列表，再用 Pydantic 校验输出，就能一次完成过滤。

```text
Chroma 召回候选（最多 5 条） ─▶ 一次模型调用核对主题 ─▶ 仅保留相关候选展示到页面
```

### 2.1 新建 `relevance.py` 批量核对候选相关性

新建 `backend/app/agent/relevance.py`，写入完整内容：

```python
from typing import Any

from pydantic import BaseModel, Field

from app.services import llm_service

_RELEVANCE_PROMPT = """你负责核对语义检索候选是否真正符合用户的问题主题。
只输出一个 JSON 对象，格式为：{"relevant_ids":[编号列表]}，不要输出 Markdown 或解释。
判断规则：
- 仅保留文本内容明确符合问题主题的候选编号；没有符合项时返回空列表 []。
- 不要因为字面沾边就保留。例如问「支持降噪的蓝牙耳机」时，只写静音按键的鼠标不相关；问「鞋子尺码偏大」时，说短裤尺码偏小的评价不相关。
- 只能从提供的候选编号中选择，不能编造不存在的编号。"""


class RelevanceDecision(BaseModel):
    """模型核对后保留的候选编号列表。"""

    relevant_ids: list[int] = Field(default_factory=list, description="相关候选编号")


def filter_relevant_rows(
    question: str, kind: str, rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """核对语义候选是否符合问题主题，只保留通过核对的记录。"""
    if not rows:
        return []

    lines = []
    for row in rows:
        if kind == "product":
            text = f"商品：{row['name']}；类目：{row['category']}；描述：{row['description']}"
        else:
            text = f"商品：{row['product_name']}；评分：{row['rating']}；评价：{row['content']}"
        lines.append(f"[{row['id']}] {text}")

    user_prompt = f"用户问题：{question}\n\n候选列表：\n" + "\n".join(lines)
    answer = llm_service.complete_text(_RELEVANCE_PROMPT, user_prompt)
    decision = RelevanceDecision.model_validate_json(answer)
    allowed = set(decision.relevant_ids)
    # 按原始相似度顺序过滤；若模型编造了不存在的编号，会被 in allowed 自动忽略。
    return [row for row in rows if row["id"] in allowed]
```

模型调用失败或返回的 JSON 格式不合法时，异常直接向上抛出，由现有 SSE 错误处理结束请求，不把未核对的候选降级放行。

### 2.2 在语义查询节点接入相关性核对

在 `backend/app/agent/nodes.py` 的应用模块导入区，将 `from app.agent import context` 改为：

```python
# 「新增」引入主题相关性核对模块
from app.agent import context, relevance
```

替换 `node_semantic_query()`：

```python
def node_semantic_query(state: AgentState) -> AgentState:
    """检索商品或评价并核对主题相关性，只保留相关记录。"""
    kind = "product" if state["action"] == "semantic_product" else "review"
    raw_rows = semantic_service.search_records(state["question"], kind)
    # 「新增」检索到候选时发出进度并核对主题相关性；无候选时直接返回空列表。
    if raw_rows:
        get_stream_writer()("正在核对检索结果的相关性...")
    rows = relevance.filter_relevant_rows(state["question"], kind, raw_rows)
    return {"sql": "", "rows": rows, "truncated": False}
```

在同一文件的 `node_prepare_result()` 中，替换构造 `summary` 的 `if / else` 块（保留上方的 `result` 组装和末尾 `return`）：

```python
    if state["action"] == "sql":
        summary = f"查询完成，共查询到 {len(rows)} 行；统计值请查看表格。"
        if state["truncated"]:
            summary += " 已达到查询行数上限，可能还有更多记录。"
    else:
        # 「新增」区分核对后保留条数与最大检索条数
        summary = (
            f"核对后保留 {len(rows)} 条相关语义结果"
            f"（最多检索 {semantic_service.TOP_K} 条）。"
        )
```

---

## 3. 在对话页验证过滤效果与回归

启动后端和前端，打开对话页，在新对话中依次发送以下问题：

| 输入 | 核对重点 |
| --- | --- |
| 「有哪些支持降噪的蓝牙耳机？」 | 过程区出现「正在核对检索结果的相关性...」；结果表格保留「静音蓝牙耳机」，过滤掉只写静音按键的鼠标 |
| 「哪些评价提到鞋子尺码偏大？」 | 过程区出现相关性核对提示；结果表格保留「轻云运动跑鞋」提到尺码偏大的评价，过滤掉短裤尺码偏小的评价 |
| 「不足五十块的商品」 | 仍走 SQL 查询，过程区与结果表格保持正常 |

具体保留条数和模型措辞可能随模型与数据略有变化；核对重点是过程区出现相关性核对提示、明显跑题候选已被过滤，且 SQL 路径不受影响。

下一节将打通两条查询路径：SQL 查出逐条评价明细后，按商品范围补充 Chroma 检索，并按评价编号去重合并为统一证据。

## 本节代码下载

本节结束代码见 [第 16 节 Release私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-16-video-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。
