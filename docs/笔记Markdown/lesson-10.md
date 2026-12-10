# 10. 查询路由与自动选择检索方式

[课程目录](README.md) · [HTML 版本](../HTML/lesson-10.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/d5642cfa9048421daff2517f243ac7d4?pane=note)

上一节通过 `商品语义：`、`评价语义：` 选择检索入口。本节移除这段前缀判断，让程序根据问题自动选择已有的查询函数：

| 问题 | 查询方式 | 原因 |
| --- | --- | --- |
| 查询订单 id = 19 | SQL | 订单编号需要精确匹配 |
| 订单总共有多少笔 | SQL | 统计需要计算符合条件的全部数据 |
| 洗衣液 2L 有哪些评价 | SQL | 完整商品名可以作为明确筛选条件 |
| 评分低于 3 分的评价 | SQL | 评分条件需要精确过滤 |
| 适合日常清洁的商品 | 商品语义检索 | 按商品描述的含义寻找候选 |
| 香味清淡、不刺鼻的评价 | 评价语义检索 | 不要求评价原文包含同样的关键词 |

“查询路由”就是在执行查询之前，选择使用哪条流程。已有的 SQL 生成与校验、向量检索和数据库回查继续使用，不把这些功能重新实现一遍。

开始前，确认第 9 节的 `semantic_service.search_records()`、`TOP_K`、`QueryResult.vue` 和 `done.result` 展示已经可用。

## 1. 为什么先用规则选择

大模型可以判断查询意图，但需要新增提示词、解析模型返回值，并处理判断失败。本节先用规则组织已有查询能力：明确编号、完整商品名、统计和筛选条件优先走 SQL，其余问题按商品或评价选择语义检索。规则本身不调用聊天模型。

这里将“选择查询方式”与“生成 SQL”分开。SQL 路径仍需调用聊天模型，语义路径仍需调用向量模型；省去的是额外的模型路由请求。需要更复杂的意图识别时，可以扩展路由函数或接入模型判断，后面的查询函数不必随之改写。

这些规则是本节覆盖的表达方式，不能理解成通用自然语言分类器。商品名先匹配数据库里的完整名称，不自动识别简称；没有明确条件、也未指定商品或产品的问题默认进入评价语义检索，仍可能返回不相关候选。

![第10节图解 1](assets/diagram-10-01.svg)

图中的判断顺序就是代码顺序。例如“哪些商品的订单最多”同时包含商品和统计含义，必须先走 SQL，不能先看到“商品”就进入语义检索。

## 2. 新增查询路由服务

新建 `backend/app/services/query_router_service.py`，写入以下完整代码。使用已有的 SQLAlchemy 依赖，不修改 `requirements.txt`。

```python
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
        return {"route": "semantic", "kind": "product", "reason": "按商品描述的含义检索"}

    return {"route": "semantic", "kind": "review", "reason": "未识别到明确条件，默认检索评价"}
```

### 2.1 路由结果包含什么

| 字段 | 取值与用途 |
| --- | --- |
| `route` | `sql` 或 `semantic`，决定调用哪类查询函数 |
| `kind` | 语义查询使用 `product` 或 `review`；SQL 查询为空字符串 |
| `reason` | 说明为什么选择这条流程，用于过程区展示和排错 |

`load_product_names()` 只读取名称，不重新建立向量索引。`scalars()` 取出每行第一列的名称，`list(...)` 将结果变成字符串列表。当前数据量较小，每轮读取一次，能够看到新增商品；读取失败时直接报错。

`decide_query_route()` 不访问数据库，也不调用模型，同样的问题和商品名列表会得到同样的路由结果。`re.compile()` 将支持的表达整理成一个匹配规则；`re.IGNORECASE` 让 `id`、`ID` 和订单号前缀的大小写不影响匹配。

订单号两边的 `(?<![A-Za-z0-9])`、`(?![A-Za-z0-9])` 分别检查前后不是英文字母或数字，防止从更长的英数字标识中截出一段编号，同时允许编号紧邻中文，例如“查询EO20260018的评价”。这里不用 `\b`，因为 Python 正则将中文和英数字都视为单词字符，中文与编号之间不一定存在单词边界。

“低分”沿用 SQL 提示词中的 `rating <= 2` 口径；上架、下架与待复核对应已有状态字段。这些词只影响路由选择，具体 SQL 仍由 `generate_sql()` 生成，再经过校验。路由不是执行权限检查，写操作仍应被 SQL 生成规则、校验器和数据库只读权限拒绝。

“数量、总数、总计、几件”等表达也属于统计意图，必须进入 SQL 路径。“商品／产品”和“评价／评论”的编号写法使用同一套规则，避免明确编号的问题退回语义候选。

评分中的 `分(?!\s*钟)` 表示“分”后面不能紧跟“钟”，中间允许有空格。因此“三分钟清洁”不会被当成“三分评价”。这类商品用途描述仍按含义检索，只返回候选，不保证候选满足精确时长。

`any(...)` 只需找到一个完整商品名就成立。“洗衣液 2L”会匹配同名商品，“洗衣液”不会自动补成完整名称。这里也不是严格的实体识别，例如在否定句中提到商品名仍可能命中；需要精确理解否定和复杂指代时，应扩展规则或使用模型判断。

### 2.2 先验证路由，不调用模型

在 `backend` 目录的 PowerShell 终端运行。下面使用显式商品名列表，因此这组验证也不连接数据库：

```powershell
.\.venv\Scripts\python.exe -c "from app.services.query_router_service import decide_query_route; names = ['洗衣液 2L']; print(decide_query_route('查询订单 id = 19', names)); print(decide_query_route('洗衣液 2L 有哪些评价', names)); print(decide_query_route('适合日常清洁的商品', names)); print(decide_query_route('香味清淡、不刺鼻的商品的评价', names))"
```

依次检查 `route/kind` 为 `sql/空字符串`、`sql/空字符串`、`semantic/product` 和 `semantic/review`。`reason` 用于解释选择，不参与 SQL 生成或向量打分。

### 2.3 补充编号查询的 SQL 提示规则

路由能识别编号，还需要 SQL 模型把编号简写理解成查询需求。在 `backend/app/services/nl2sql_service.py` 的 `SYSTEM_PROMPT` 多行字符串内，紧接“写操作、缺少必要数据或查询条件不明确时，只输出 UNSUPPORTED。”之后追加以下文字，保留其他规则：

```latex
“产品”与“商品”都指 products，“评论”与“评价”都指 reviews。
仅给出明确业务对象和 ID 或编号，例如“产品 ID=8”“评论编号 19”，也视为查询请求。
未指定返回字段时返回该记录的业务明细，按对应表的 id 精确匹配；用户给出的 ID 是查询条件，不是模型编造的 ID。
```

这里修改的是已有提示词内容，`generate_sql()` 和 SQL 校验函数保持原样。它让简写编号与完整问句使用相同的查询含义；实际生成的 SQL 仍必须经过校验，模型返回 `UNSUPPORTED` 时仍按错误处理，不能退回未经编号过滤的语义候选。

## 3. 替换对话服务的入口选择

修改文件：`backend/app/services/chat_service.py`。

| 位置 | 修改方式 |
| --- | --- |
| 导入区域 | 统一为下方导入，新增 `query_router_service`，其余依赖继续使用 |
| `_json_value()`、`_sse()`、`_reply_chunks()`、`logger` | 保留已有定义 |
| `stream_chat()` | 用下方完整函数替换，移除原来的四种前缀匹配循环 |
| `nl2sql_service.py` 的 `SYSTEM_PROMPT` | 按前面的说明补充编号简写与同义对象规则；保留已有函数 |
| `semantic_service.py`、前端组件、接口文件 | 使用已有实现，无需新增接口或事件类型 |

将文件开头的导入区域统一为：

```python
from datetime import date, datetime
from decimal import Decimal
import json
import logging
from time import perf_counter
import traceback
from typing import Any, Generator

from openai import APIError

from app.database import QuerySessionLocal, query_engine
from app.services import nl2sql_service, query_router_service, semantic_service
```

这里统一采用模块调用方式，如 `semantic_service.search_records(...)`。原来直接导入的 `TOP_K`、`search_records` 不再需要，避免两种调用方式混用。模块级的 `logger = logging.getLogger(__name__)` 继续保留。

下面是完整替换函数，包含路由、语义和 SQL 三部分。空问题检查最先执行；路由只选择执行路径，不生成答案。

```python
def stream_chat(
    question: str, user_id: int | None = None
) -> Generator[str, None, None]:
    """SSE对话  按协议下发一次对话事件"""
    # 空白问题在入口处拒绝，避免继续读取商品名或请求模型。
    if not question.strip():
        yield _sse("error", {"message": "对话内容不能为空"})
        return

    # status 只更新过程区，让页面先显示当前处理步骤。
    yield _sse("status", {"message": "正在判断查询的方式..."})

    try:
        # 从只读库取得完整商品名，作为精确名称匹配的依据。
        product_names = query_router_service.load_product_names()
        # 规则返回查询方式、语义类型和理由，这一步不调用聊天模型。
        decision = query_router_service.decide_query_route(question, product_names)
    except ValueError as exc:
        # 输入或只读连接配置检查未通过，直接展示明确原因并结束。
        yield _sse("error", {"message": str(exc)})
        return
    except Exception:
        # 其他异常返回统一提示，避免向页面暴露内部异常细节。
        logger.exception("查询路由失败")
        yield _sse("error", {"message": "查询路由失败，请检查后端的日志和数据库配置"})
        return

    # 英文标识供程序判断，中文名称只用于页面展示。
    route = decision["route"]
    # 映射中没有对应值时显示兜底文字，不改变实际的路由结果。
    route_lable = {"sql": "SQL查询", "semantic": "语义检索"}.get(route, "未知路由")

    yield _sse(
        "status",
        {"message": f"路由选择：【{route_lable}】，原因：{decision['reason']}"},
    )
    # 只有语义路由进入此分支；查询结束后返回，防止继续生成 SQL。
    if decision["route"] == "semantic":
        try:
            # product 和 review 决定检索哪一类向量及回查哪张业务表。
            kind = decision["kind"]
            # 展示中文类型，传给检索服务的 kind 仍保留英文值。
            kind_lable = {"product": "商品", "review": "评价"}.get(kind, "数据")
            # 将本轮检索对象告知页面，便于核对分流是否正确。
            yield _sse("status", {"message": f"正在进行{kind_lable}的语义检索"})
            # 将问题向量化、排序候选，并按候选顺序回查原始记录。
            rows = semantic_service.search_records(
                question, kind
            )  # 检索与回查一步完成。

            # 统一结果结构，让两条查询路径复用同一个表格组件。
            result_payload = {
                "sql": "",  # 语义检索没有生成sql，前端可以隐藏sql的语句显示区域
                # 用首行字典的键确定列顺序；没有数据时返回空列。
                "columns": list(rows[0]) if rows else [],
                # 将 Decimal、日期等转成可传输的值，再还原为列表和字典。
                "rows": json.loads(
                    json.dumps(rows, ensure_ascii=False, default=_json_value)
                ),
                "truncated": False,  # 语义结果受 Top K 限制，不使用 SQL 截断标记。
            }
            # 在 try 内提前序列化完成事件，失败时不发送成功摘要。
            done_event = _sse("done", {"result": result_payload})
        except ValueError as exc:
            # 问题或索引检查未通过，发送错误后结束，不进入成功输出。
            yield _sse("error", {"message": str(exc)})
            return
        except Exception:
            # 其他异常返回统一提示，避免向页面暴露内部异常细节。
            yield _sse("error", {"message": "语义检索失败，请检查后端的日志和索引设置"})
            return

        # 异常分支均已 return；能执行到这里说明检索与结果构造成功。
        # 摘要只说明候选数量，是否相关仍需查看原文。
        yield _sse(
            "token",
            {
                "content": f"找到{len(rows)}条相似的语义结果（最多展示 {semantic_service.TOP_K} 条，请结合原文判断）"
            },
        )
        # done 携带表格结果，并触发前端结束加载和计时。
        yield done_event
        return  # 结束本轮，防止同一问题继续进入 SQL 生成。

    # 语义分支已在前面返回，执行到这里说明选择的是 SQL 查询。
    yield _sse("status", {"message": "准备生成查询语句..."})

    try:
        # 保存起始时刻，后面用时间差记录本段处理耗时。
        started = perf_counter()
        # 模型只生成待校验 SQL；返回 UNSUPPORTED 时由服务转为 ValueError。
        sql = nl2sql_service.generate_sql(question)
        logger.info("大模型生成SQL耗时：%.2f 秒", perf_counter() - started)

        # 记录模型原始输出，便于与后面实际执行的安全 SQL 对照。
        logger.info("原始的SQL：%s", sql)
    except ValueError as exc:
        # 模型拒绝查询或配置检查未通过，展示原因后结束。
        yield _sse("error", {"message": str(exc)})
        return
    except APIError:
        # SDK 调用失败与查询条件错误分开提示，便于检查服务和 API 配置。
        yield _sse(
            "error", {"message": "大模型调用失败，请检查服务地址、模型的状态和API余额"}
        )
        return
    except Exception:
        # 其他异常返回统一提示，避免向页面暴露内部异常细节。
        yield _sse("error", {"message": "生成SQL失败，请稍后重试"})
        return

    # 生成成功不代表可以直接执行，下一步仍需校验并限制查询范围。
    yield _sse("status", {"message": "SQL生成成功，正在做结构校验"})

    try:
        # 没有只读查询引擎时拒绝执行，避免使用未配置的数据库会话。
        if query_engine is None:
            raise ValueError("请配置只读查询数据库连接")
        # 独立管理只读查询会话；离开 with 后释放会话资源。
        with QuerySessionLocal() as db:
            started = perf_counter()
            # 校验 SQL、补充行数与超时限制后执行，返回查询结果和截断标记。
            safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)
            logger.info("SQL校验和执行查询耗时：%.2f 秒", perf_counter() - started)
        # 统一结果结构，让两条查询路径复用同一个表格组件。
        result_payload = {
            # 展示实际执行的 SQL，而不是模型尚未校验的原始输出。
            "sql": safe_sql,
            # 用首行字典的键确定列顺序；没有数据时返回空列。
            "columns": list(rows[0]) if rows else [],
            # 将 Decimal、日期等转成可传输的值，再还原为列表和字典。
            "rows": json.loads(
                json.dumps(rows, ensure_ascii=False, default=_json_value)
            ),
            "truncated": truncated,
        }
        # 在 try 内提前序列化完成事件，失败时不发送成功摘要。
        done_event = _sse("done", {"result": result_payload})
    except ValueError as exc:
        # SQL 校验或业务条件检查失败，报错后结束，不回退到语义检索。
        yield _sse("error", {"message": str(exc)})
        return
    except Exception as exc:
        # 其他异常返回统一提示，避免向页面暴露内部异常细节；在后端输出完整异常。
        traceback.print_exception(exc)
        yield _sse("error", {"message": "执行查询操作异常，请稍后重试"})
        return
    # 只有查询和结果序列化均成功，才发送下面的成功摘要。
    yield _sse("status", {"message": "查询成功，正在整理结果"})
    # len(rows) 是返回行数；聚合查询的业务总量应读取表格中的统计字段。
    summary = f"查询完成，共查询到 {len(rows)}行；统计值请查看表格"
    # 取满行数上限可能仍有更多数据，提示截断但不把它说成确定事实。
    if truncated:
        summary += "已达到查询行数的上限，可能还有更多记录"
    # token.content 使用字符串，由前端追加到回答区。
    yield _sse("token", {"content": summary})

    # done 携带表格结果，并触发前端结束加载和计时。
    yield done_event
```

### 3.1 重点检查数据怎样流转

路由返回的 `kind` 只在语义分支使用。用户的原问题保持不变，SQL 生成和语义检索各自接收它，不再先切掉前缀。

`decision` 没有写进 `done.result`，选择理由通过已有的 `status.message` 发送。前端过程区会直接显示理由，表格继续读取 `columns`、`rows`、`sql`、`truncated`，无需修改解析协议。

成功摘要放在对应的 `try/except` 之后。异常分支发送 `error` 后立即 `return`，所以失败时不会再发送成功摘要或 `done`。语义分支成功后也有 `return`，因此不会同时触发 SQL 流程。

SQL 的 `token.content` 使用字符串，与事件协议保持一致。摘要说的是“返回多少行”，不能把聚合查询返回的一行理解成只有一笔订单，实际统计值以表格里的字段为准。

## 4. 在终端和页面验证

### 4.1 终端检查完整事件

在 `backend` 目录 PowerShell 终端运行。该命令会真实读取商品名，并根据路由调用已经配置的模型和数据库：

```powershell
.\.venv\Scripts\python.exe -c "from app.services.chat_service import stream_chat; print(''.join(stream_chat('香味清淡、不刺鼻的评价')))"
```

应先看到判断查询方式和选择理由，之后出现语义检索状态、摘要与 `done`。`done.result.sql` 为空，记录中包含原文和 `similarity`；这些记录只是相近候选，不是严格筛选结果。

再验证订单查询：

```powershell
.\.venv\Scripts\python.exe -c "from app.services.chat_service import stream_chat; print(''.join(stream_chat('查询订单 id = 19')))"
```

应看到 SQL 路由理由、SQL 生成与校验状态，最后是查询摘要和包含执行 SQL 的结果。具体订单是否存在取决于当前数据库，不把固定行数作为验收条件。

最后直接验证后端的空问题分支。它不应查询数据库或调用模型，只返回一条 `error` 事件：

```powershell
.\.venv\Scripts\python.exe -c "from app.services.chat_service import stream_chat; print(''.join(stream_chat('   ')))"
```

### 4.2 页面检查三条路径与优先级

按第 5 节 5.1 的方式启动后端和前端；后端已运行时确认保存后的函数已重新加载。下面使用课程示例数据，其中商品表含完整名称 `洗衣液 2L`；使用自建数据时替换为实际商品名。登录后在“数据分析对话”中依次输入以下问题，均无需添加前缀：

| 输入 | 应观察到的行为 |
| --- | --- |
| 查询订单 id = 19 | SQL 路径，结果可以展开执行 SQL |
| 儿童益智积木 有哪些评价 | 完整名称匹配后走 SQL，检查查询条件和商品归属 |
| 订单总共有多少笔 | SQL 聚合，统计值在表格中；不使用五条向量候选计算总量 |
| 商品数量、评价总数、商品总计几件 | SQL 聚合，返回统计值，不返回五条语义候选 |
| 产品 ID=8、评论编号 19 | SQL 路径，分别按商品 ID 和评价 ID 精确查询 |
| 评分低于 3 分的评价 | SQL 路径，返回记录的评分应满足条件 |
| 低分评价 | SQL 路径，沿用评分不高于 2 分的口径 |
| 已下架的商品 | SQL 路径，检查 `shelf_status` 是否按 `off_shelf` 筛选 |
| 适合日常清洁的商品 | 商品语义检索，最多五条，含商品描述和相似度 |
| 香味清淡、不刺鼻的评价 | 评价语义检索，最多五条，含评价原文和所属商品 |
| 与商品香味有关的评价 | 同时包含商品和评价时检索评价，不返回商品描述 |
| 商品价格低于 50 元 | 明确价格条件优先走 SQL，不被“商品”一词分流到向量检索 |
| 有没有三分钟就能完成清洁的商品 | 商品语义检索，不把“三分”误当成评分；返回候选不代表满足精确时长 |

输入为空或全是空格时，页面发送按钮禁用；通过回车提交时显示“请先输入问题”，不会进入后端或启动本轮加载。后端判空使用前面的终端命令单独验证。

向量或聊天服务调用失败时，页面显示对应错误，后端日志保留异常；失败不应再出现本轮成功结果。

这两种语义检索仍沿用第 8、9 节的 Top K 与原文展示，不设置新的相关性阈值，也不根据候选自动生成业务结论。

## 5. 路由结果不符合预期时

先查看过程区的选择理由，再判断查询函数本身是否出错，避免把“选错查询方式”和“选对路径但查询失败”混在一起。

| 现象 | 检查位置与处理 |
| --- | --- |
| 输入自然语言后仍要求前缀，或过程区没有路由理由 | 确认替换的是完整 `stream_chat()`，且后端已加载新代码 |
| 报 `query_router_service` 未定义 | 检查新增文件路径与导入区域，服务目录已有包结构，无需在 `__init__.py` 注册函数 |
| 读取商品名失败 | 检查只读连接、`products` 表及后端日志；不把数据库异常当作空商品列表 |
| 商品简称走了语义检索 | 本节只匹配完整名称，如 `洗衣液 2L`；简称归一需要另加规则，不能声称已精确筛选商品 |
| 统计结果只来自五条评价 | 确认统计词先匹配 `STRUCTURED_PATTERN`，检查是否误进语义分支 |
| SQL 校验或执行失败 | 按原错误处理结束；本节不自动改走语义查询，避免用候选片段冒充统计或精确筛选结果 |
| 同时要求语义含义和精确条件，结果只满足部分要求 | 当前只选择一条查询路径，还未组合精确过滤与向量排序；核对实际 SQL 或候选原文，不能宣称已支持混合查询 |
| 无关问题也返回评价候选 | 默认评价语义检索只是兜底选择，不能证明问题属于电商业务；业务范围判断尚未加入 |

## 6. 补充仅输入商品名时的默认查询规则

在 `backend/app/services/nl2sql_service.py` 的 `SYSTEM_PROMPT` 多行字符串内追加以下规则，保留已有内容：

```text
用户仅提供完整商品名称时，默认查询该商品的基本信息。
按 products.name 精确匹配，返回 id、name、category、description、price、stock。
```

## 7. 本节总结

本节将临时前缀入口替换为自动查询路由，直接根据自然语言问题选择已有查询能力：

- 编号、完整商品名、统计与明确筛选条件优先走 SQL；模糊描述按商品或评价选择语义检索。
- 路由规则负责选择流程，SQL 提示词负责说明查询含义，校验器和只读数据库权限负责约束执行。选择了 SQL 路径，也仍可能因查询需求不明确而被拒绝。
- 两条查询路径复用原有 SSE 协议和表格组件。`status` 展示过程，`token` 发送简短摘要，`done.result` 提供结果；失败时发送 `error` 后立即结束。
- 验证既要检查返回内容，也要检查路由是否正确，并覆盖统计问法、编号同义名称、“分／分钟”等容易误判的表达。语义候选不能代替全量统计或精确筛选结果。

当前每轮仍独立处理问题，只根据本轮文字和商品名列表判断，不会自动理解上一轮提到的对象。

## 8. 本节代码下载

本节结束代码：[lesson-10-end（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-10-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。

下一节处理连续追问。例如，先问“电动牙刷套装的价格是多少”，再问“它有哪些低分评价”，系统需要结合前文，将“它”补全为“电动牙刷套装”，再选择查询方式并执行。重点是明确上下文需要保存哪些信息、追问时如何复用、切换话题时何时清空，以及如何避免不同会话之间互相影响。验证时会对照独立问题与连续追问的结果，检查上下文是否被正确使用。
