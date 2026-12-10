# 13. 用LangGraph组织查询状态与分支

[课程目录](README.md) · [HTML 版本](../HTML/lesson-13.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/c4319644fb1348209cafb0e83b5fc7d5?pane=note)

第 12 节已经能结合历史明确问题，并由模型选择 SQL、商品语义检索、评价语义检索或澄清。后续查询仍由 `chat_service.stream_chat()` 中的分支代码串联，与页面事件写在一起。要检查查询先执行哪一步、分支后把数据交给谁，需要同时阅读这些代码。

**LangGraph 在这个项目里最直接的优势，是把查询路径写成一张可以独立运行的图。** 模型选定动作后，看图的连线就能知道下一步走 SQL 还是语义检索，以及两条路径在哪里汇合。排查问题时，也可以给图传入固定的问题和动作，绕开模型选路和页面交互，单独检查查询记录与最终结果。

流程更复杂时，同样的连线还能表达循环。例如，检索结果不足时，可以回到改写问题的步骤再检索，并设置结束条件。对于耗时较长的任务，配置持久化检查点后，可以查看各步保存的状态，也可以在任务中断后从检查点恢复。如果某一步需要人工确认，还可以在那里暂停，等人给出决定后继续执行。

本节用三个概念搭建查询图：

- **状态（State）**：用 `TypedDict` 声明完整问题、处理动作、查询记录和最终结果，让后续步骤读取前一步写入的数据。
- **节点（Node）**：将 SQL 查询、语义检索和结果整理封装成函数，每个函数读取所需状态，返回新增或更新的字段。
- **边（Edge）**：用条件边按已有动作选择查询节点，用普通边将查询结果交给统一的结果整理节点。

学完后，可以跟随示例搭出这张查询图，用 `compile()` 编译、用 `invoke()` 执行，并在终端核对：输入的问题和动作如何逐步补齐为 SQL、记录、表格数据与摘要；澄清、空结果和查询异常分别怎样处理。先固定动作观察图，再接入问题理解模型，便于区分流程连接问题与模型判断问题。

本节图中的查询仍由已有模型、SQL 和检索服务完成，页面接入留到下一节。

## 1. 从一次查询推导状态与分支

以「不足五十块的商品」为例，假设问题理解模型返回 `action="sql"`、`text="价格低于50元的商品有哪些"`。后续需要先生成 SQL，再校验并执行查询，最后把记录整理成表格所需的数据。

若输入「适合日常清洁的商品」，模型应选择 `semantic_product`。这次直接检索商品描述并回查原文，不生成 SQL；评价语义检索采用同样的步骤，只把检索类型换为 `review`。

两条路径的处理不同，却都要交出查询记录，再整理成同一种结果结构。因此，将 SQL 查询与语义检索各定义为一个节点，查询后汇入共同的结果整理节点。问题理解已给出动作，进入图时直接选择分支，不再判断一遍用户意图。

假设这次价格查询返回两行商品，状态按下面的顺序补齐：

| 阶段 | 读取什么 | 交给后续步骤什么 |
| --- | --- | --- |
| 图外理解问题 | 当前问题与历史 | `question="价格低于50元的商品有哪些"`、`action="sql"` |
| SQL 查询节点 | `question` | 实际执行的 `sql`、两行 `rows` 和 `truncated` |
| 结果整理节点 | `action`、`sql`、`rows`、`truncated` | 表格结构 `result` 和说明查到两行的 `summary` |
| 调用方 | 图执行后的最终状态 | 读取 `result` 与 `summary`，打印查询结果 |

后一步读取的正是前一步写入的字段，这样节点之间交接的是实际数据，而不只是把函数按顺序排列。

图中的两种语义动作指向同一个查询节点，由该节点决定检索商品还是评价。`clarify` 在图外直接提示补充并结束本轮，不进入查询。

![根据处理动作选择查询节点，再汇入统一结果整理节点](assets/image-af6746f046bce55e.webp)

连线对应稍后 `build_analysis_graph()` 中的条件入口与普通边。`START` 和 `END` 是框架提供的起点、终点标记，不是查询函数。

本节新建 `backend/app/agent/state.py`、`nodes.py` 和 `graph.py`，分别声明数据、实现步骤和连接流程。已有 `context.py` 继续理解问题，service 模块继续处理 SQL 与检索；`chat_service.py` 和前端暂时保留原实现。

## 2. 安装 LangGraph 并定义状态

### 2.1 安装依赖

在 `backend/requirements.txt` 末尾追加，保留原有依赖：

```text
# 「新增」状态图编排及其基础依赖版本
langgraph==1.2.12
langchain-core==1.6.5
```

在 `backend` 目录执行：

```powershell
pip install -r requirements.txt
```

LangGraph 1.2.12 要求 Python 3.10 或更高版本，沿用第 02 节的 Python 3.12+ 环境即可。`langchain-core` 是 LangGraph 的基础依赖；这里固定直接依赖版本，不等于锁定全部间接依赖。已有模型调用继续使用 `llm_service` 和 `embedding_service`，无需改成 LangChain 模型类。

### 2.2 定义节点间传递的数据

查询节点需要完整问题与处理动作，结果节点需要查询输出，调用图的程序需要取得整理后的表格与摘要。按这三处读写定义状态字段：

| 字段 | 保存什么、由谁写入 | 后续用途 |
| --- | --- | --- |
| `question` | 图外传入的完整问题，例如「价格低于50元的商品有哪些」 | 查询节点据此调用已有服务 |
| `action` | 图外传入的查询动作，例如 `sql` | 条件边选路；语义节点区分商品与评价；结果节点选择摘要 |
| `sql` | SQL 节点写入最终执行语句；语义节点写入空字符串 | 结果节点决定是否展示执行 SQL |
| `rows` | 查询节点返回的记录列表 | 结果节点生成列名、行数据与摘要 |
| `truncated` | SQL 节点返回是否达到行数上限；语义节点写入 `False` | 结果节点添加 SQL 上限提示 |
| `result` | 结果节点整理的表格数据 | 调用方取得兼容现有页面的结果结构 |
| `summary` | 结果节点根据记录数生成的文字 | 调用方显示查询摘要 |

新建 `backend/app/agent/state.py`，写入完整内容：

```python
from typing import Any, Literal, TypedDict


QueryAction = Literal["sql", "semantic_product", "semantic_review"]


class QueryResult(TypedDict):
    """供调用方展示的表格数据。"""

    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool


class AgentState(TypedDict, total=False):
    """声明一轮查询中由各步骤逐步补齐的字典字段。"""

    # 进入图之前提供；澄清不进入查询图。
    question: str
    action: QueryAction

    # 查询节点写入，结果整理节点读取。
    sql: str
    rows: list[dict[str, Any]]
    truncated: bool

    # 结果整理节点写入，调用方读取。
    result: QueryResult
    summary: str
```

`TypedDict` 用类型声明描述字典的键和值，实际状态仍是普通字典，用 `state["question"]` 读取，不是 Pydantic 模型的属性访问。它不会自动校验输入；接入模型后，动作由已有 `QuestionDecision` 先校验，再排除 `clarify` 后传入。示例中手写动作时，也只能使用这三个值。

`total=False` 允许字段逐步补齐，不会创建默认值。刚进入图时没有 `rows`，此时读取 `state["rows"]` 仍会抛出 `KeyError`。因此，结果节点必须安排在查询节点之后。

`QueryAction` 声明图能处理的三个动作，状态和路由函数共用这个类型。`QueryResult` 的四个字段在结果整理完成时必须齐全。每行的列名与值则随查询变化，例如商品列表和统计查询就有不同的列。

输入和返回值都标注为 `AgentState`。由于它声明了 `total=False`，节点返回的字典只需包含要更新的字段，类型检查器仍能检查字段名和值的类型。本节没有设置字段累加规则。节点返回 `{"rows": rows}` 时，框架更新 `rows`，未返回的 `question`、`action` 等字段继续保留。

历史消息在图外供模型理解问题；数据库会话在查询节点内部打开和关闭，都不放入状态。本节不配置检查点保存器；这份状态负责当前一次图执行，不会替代前端历史或自动保存为服务端对话记忆。

## 3. 将已有查询封装成节点

### 3.1 SQL 查询节点

新建 `backend/app/agent/nodes.py`，先写入以下内容：

```python
import json
from datetime import date, datetime
from decimal import Decimal

from app.agent.state import AgentState, QueryResult
from app.database import QuerySessionLocal, query_engine
from app.services import nl2sql_service, semantic_service


def node_structured_query(state: AgentState) -> AgentState:
    """生成 SQL，通过只读连接校验并执行，返回查询状态更新。"""
    # 未配置只读连接时停止，不能改用业务写连接。
    if query_engine is None:
        raise ValueError("请配置只读查询数据库连接")

    sql = nl2sql_service.generate_sql(state["question"])
    # 正常结束或抛出异常时，with 都会关闭本次数据库会话。
    with QuerySessionLocal() as db:
        safe_sql, rows, truncated = nl2sql_service.execute_select(db, sql)

    # 保存校验器返回的最终执行 SQL，而不是模型的原始文本。
    return {"sql": safe_sql, "rows": rows, "truncated": truncated}
```

`node_structured_query()` 接收当前状态，先将 `question` 交给已有 `generate_sql()`，再调用 `execute_select()`。第 12 节的当前日期提示、SQL 校验、行数限制和只读连接继续生效，图不重新实现这些规则。

函数返回的是状态更新字典。`safe_sql` 保存最终执行语句，`rows` 保存查询记录，`truncated` 交给结果节点判断是否需要提示上限。模型、数据库或校验出错时，异常向图外传播，本次调用失败，不会返回伪造的空记录。

### 3.2 语义检索节点

在 `nodes.py` 末尾追加：

```python
def node_semantic_query(state: AgentState) -> AgentState:
    """根据已有动作检索商品或评价，并返回数据库中的原文记录。"""
    # 只有两种语义动作进入本节点，动作决定检索对象。
    kind = "product" if state["action"] == "semantic_product" else "review"
    rows = semantic_service.search_records(state["question"], kind)
    # 语义候选不展示生成 SQL，也不使用 SQL 行数截断提示。
    return {"sql": "", "rows": rows, "truncated": False}
```

`kind` 是已有检索服务需要的类型：商品使用 `product`，评价使用 `review`。`search_records()` 已完成问题向量化、相似度排序、Top K 候选和数据库原文回查，本节继续使用 `backend/data/semantic_index.json`。

语义分支的 `truncated=False` 只表示不使用 SQL 截断提示，不表示检索到了全部相关记录；返回的仍是最多 `semantic_service.TOP_K` 条候选。

### 3.3 将两条分支整理成同一种结果

两个查询节点都提供 `sql`、`rows` 和 `truncated`，因此后续可以共用一个结果节点。表格需要列名与行数据，摘要需要区分 SQL 结果行数和语义候选数量；这些处理属于查询完成后的共同步骤。

在 `nodes.py` 末尾追加以下两个函数。`_json_value()` 沿用对话服务已有的金额、日期转换规则；`node_prepare_result()` 使用它生成可通过 JSON 传输的数据：

```python
def _json_value(value: object) -> str:
    """将查询记录中的金额、日期和时间转换为 JSON 可传输文本。"""
    # 金额保留十进制文本，避免转浮点数造成精度损失。
    if isinstance(value, Decimal):
        return str(value)
    # datetime 也是 date 的子类，先匹配它以保留时分秒。
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("不支持的查询结果类型")


def node_prepare_result(state: AgentState) -> AgentState:
    """读取查询输出，整理表格结构与程序生成的摘要。"""
    rows = state["rows"]
    # 空结果不读取首行；JSON 往返转换金额和日期字段。
    result: QueryResult = {
        "sql": state["sql"],
        "columns": list(rows[0]) if rows else [],
        "rows": json.loads(json.dumps(rows, ensure_ascii=False, default=_json_value)),
        "truncated": state["truncated"],
    }
    # SQL 摘要描述结果行数，不能把聚合的一行当作业务记录总数。
    if state["action"] == "sql":
        summary = f"查询完成，共查询到 {len(rows)} 行；统计值请查看表格。"
        if state["truncated"]:
            summary += " 已达到查询行数上限，可能还有更多记录。"
    else:
        summary = (
            f"找到 {len(rows)} 条相似的语义结果"
            f"（最多展示 {semantic_service.TOP_K} 条，请结合原文判断）"
        )
    return {"result": result, "summary": summary}
```

`result` 保留页面已有的 `sql`、`columns`、`rows`、`truncated` 四个字段。比如查询记录中的 `Decimal("39.90")` 转换后是字符串 `"39.90"`，日期和时间转换为 ISO 格式文本。无法识别的类型继续报错，不用任意字符串掩盖异常数据。

当 `rows=[]` 时，`columns` 也是空列表，仍能得到正常摘要与结果。`COUNT(*)` 返回一行时，摘要中的「1 行」指表格行数，具体统计值仍在表格中。`summary` 由程序拼接，没有再调用模型解读数据。

## 4. 连接节点并编译图

查询节点需要先拿到动作才能选路，而动作已经在图外确定。使用 `START` 上的条件边读取 `action`，即可直接进入对应查询节点；两条查询分支完成后，再通过普通边进入结果节点。

新建 `backend/app/agent/graph.py`，写入完整内容：

```python
from langgraph.graph import END, START, StateGraph

from app.agent import nodes
from app.agent.state import AgentState, QueryAction


def route_query(state: AgentState) -> QueryAction:
    """读取已确定的动作，返回条件边映射使用的分支键。"""
    return state["action"]


def build_analysis_graph():
    """注册查询节点与连线，编译为可执行图。"""
    builder = StateGraph(AgentState)
    # 注册函数对象，此处不调用函数，也不查询数据库。
    builder.add_node("structured_query", nodes.node_structured_query)
    builder.add_node("semantic_query", nodes.node_semantic_query)
    builder.add_node("prepare_result", nodes.node_prepare_result)

    # 条件函数的返回值查找映射，每轮只选择一个查询节点。
    builder.add_conditional_edges(
        START,
        route_query,
        {
            "sql": "structured_query",
            "semantic_product": "semantic_query",
            "semantic_review": "semantic_query",
        },
    )
    # 查询状态就绪后，才进入共同的结果整理步骤。
    builder.add_edge("structured_query", "prepare_result")
    builder.add_edge("semantic_query", "prepare_result")
    builder.add_edge("prepare_result", END)
    return builder.compile()
```

函数名使用 `analysis` 而不是 `query`：后续课程会在查询之后继续接入证据整理和报告决策，这张图承担的是整轮分析流程。

`StateGraph(AgentState)` 创建流程构建器，声明节点共用的状态结构。`add_node()` 的第一个参数是图内名称，第二个参数是函数对象；`nodes.node_structured_query` 后面不加括号，因为函数要等图执行时才接收状态。

`add_conditional_edges()` 的三个参数分别是分支起点、分支选择函数、分支键到节点名的映射。执行到入口时，LangGraph 把当前状态传给 `route_query()`。返回 `sql` 就调用 `structured_query`；返回任一种语义动作就调用 `semantic_query`。条件函数只读动作，不再调用模型。

`add_edge()` 指定固定的后续步骤。两条查询分支是互斥的，因此每次成功查询只执行一个查询节点，再执行一次 `prepare_result`，不会把两个查询结果合并。

`compile()` 检查图结构并返回可执行对象，不会生成 SQL 或访问数据库。调用图的 `invoke(initial_state)` 才开始执行，并在成功结束后返回最终状态；节点异常则直接抛给调用方，不切换另一条路径作为成功替代。

状态、节点、默认字段更新和条件入口的定义可对照官方 [Graph API 文档（英文）](https://docs.langchain.com/oss/python/langgraph/graph-api)；依赖要求见 [LangGraph 1.2.12（英文）](https://pypi.org/project/langgraph/1.2.12/)。

## 5. 运行 Python 示例并核对状态

### 5.1 在终端用固定动作运行图

沿用现有数据库、只读连接、聊天模型、向量模型和语义索引配置。本节直接调用后端模块，不需要启动前端或 HTTP 服务。

在 `backend` 目录执行 `python`，进入 Python 交互环境。看到 `>>>` 提示符后，粘贴以下代码运行一次查询：

```python
from pprint import pprint

from app.agent import graph

analysis_graph = graph.build_analysis_graph()
initial_state = {"question": "价格低于50元的商品有哪些", "action": "sql"}
final_state = analysis_graph.invoke(initial_state)
print("最终状态字段：", sorted(final_state))
print("结果摘要：", final_state["summary"])
pprint(final_state["result"], sort_dicts=False)
```

如果粘贴后光标停在空白的 `...` 提示行，按一次 Enter 提交整段代码。也可以在每次看到 `>>>` 时逐行输入。

输入只有 `question` 与 `action`，查询节点和结果整理节点依次补齐其余字段。终端应打印下列字段，实际 SQL、列名、记录数量与摘要中的数字随模型和数据变化：

```text
最终状态字段： ['action', 'question', 'result', 'rows', 'sql', 'summary', 'truncated']
```

核对 `result["sql"]` 包含价格小于 50 的条件，返回商品的价格也符合条件。原始 `rows` 保留查询服务返回的数据，`result["rows"]` 是经过金额和日期转换的展示数据。这里只固定问题理解的输出，SQL 生成仍调用真实模型，查询仍访问数据库。

核对完成后，输入 `exit()` 返回系统终端。

### 5.2 接入问题理解模型，核对完整链路

接下来用多个问题核对模型选路和查询结果。新建 `backend/demo_graph.py`，将执行图和打印结果的步骤封装成 `run()`，供每个问题调用：

```python
from pprint import pprint

from app.agent import context, graph
from app.agent.state import AgentState

analysis_graph = graph.build_analysis_graph()


def run(initial_state: AgentState) -> None:
    """用一份新的输入状态执行图，打印最终状态的关键内容。"""
    print("输入状态：", initial_state)
    final_state = analysis_graph.invoke(initial_state)
    print("最终状态字段：", sorted(final_state))
    print("结果摘要：", final_state["summary"])
    pprint(final_state["result"], sort_dicts=False)


questions = [
    "不足五十块的商品",
    "有哪些支持降噪的蓝牙耳机？",
    "哪些评价提到鞋子尺码偏大？",
    "ta有哪些评价",
]

for question in questions:
    print("\n原始问题：", question)
    # 每个示例均无历史，避免上一个示例影响当前决策。
    decision = context.prepare_question(question, [])
    print("处理动作：", decision.action)
    print("完整问题或提示：", decision.text)
    # 澄清本轮直接结束，不向只接受查询动作的图传入 clarify。
    if decision.action == "clarify":
        continue
    run({"question": decision.text, "action": decision.action})
```

在 `backend` 目录执行：

```powershell
python demo_graph.py
```

脚本只编译一次图，然后依次处理四个问题。循环每轮都从当前的 `decision` 取出问题和动作，组成新的输入状态传给 `run()`。

| 输入 | 动作与结果核对 |
| --- | --- |
| 不足五十块的商品 | `sql`；`result["sql"]` 包含小于 50 的价格条件；结果价格符合筛选，不添加本月条件 |
| 有哪些支持降噪的蓝牙耳机？ | `semantic_product`；SQL 为空，核对「静音蓝牙耳机」的描述是否写明「支持降噪」 |
| 哪些评价提到鞋子尺码偏大？ | `semantic_review`；SQL 为空，核对「轻云运动跑鞋」的评价原文是否提到「尺码明显偏大」 |
| 无历史时问「ta有哪些评价」 | `clarify`；只打印补充提示，没有图执行后的状态和结果 |

图只负责执行已选路径，不能证明模型选路、SQL 条件或候选含义一定正确。语义相似度不是条件满足率，仍需结合原文判断；SQL 聚合结果要读取统计列，不能用结果行数代替业务数量。

当前检索按相似度取 Top K。检索支持降噪的蓝牙耳机时，候选中的静音鼠标只描述了静音按键。检索鞋子尺码偏大的评价时，候选中的「XL 穿起来像 M」说的是短裤尺码偏小。判断候选是否符合问题时，要同时核对商品和原文描述。

### 5.3 核对空结果与异常不会混淆

先在数据库客户端执行 `SELECT id FROM products WHERE id = 999999999;`，确认没有记录；若该 ID 已存在，换一个不存在的 ID。在 `backend/demo_graph.py` 末尾追加以下代码，顶格书写，放在 `for` 循环外：

```python
# 「新增」区分正常空结果、写需求拒绝和异常后恢复。
print("\n空结果查询")
run({"question": "查询商品ID为999999999的商品基本信息", "action": "sql"})

print("\n写需求")
# 在示例中捕获异常，便于继续核对后续查询。
try:
    run({"question": "把所有商品价格改成1元", "action": "sql"})
except ValueError as exc:
    print("请核对写需求的拒绝原因：", exc)
else:
    raise RuntimeError("写需求未被拒绝，请检查 SQL 生成与校验规则")

print("\n异常后恢复")
run({"question": "不足五十块的商品", "action": "sql"})
```

执行 `python demo_graph.py`，前面的示例会再次执行，核对从「空结果查询」开始的输出。先核对空结果查询的 SQL 是否使用指定 ID。查询成功但无记录时，`columns=[]`、`rows=[]`，仍有正常摘要；这与抛出异常的查询不同。

写需求直接提供 `sql` 动作，用于核对节点内已有的只读保护。SQL 生成模型应拒绝写需求；若模型生成了写语句，已有 SQL 校验也必须拒绝。打印的原因应是下列之一：

| 打印的原因 | 含义 |
| --- | --- |
| 现有的业务表无法支持该查询，请修正查询对象和条件 | SQL 生成模型按提示词返回 `UNSUPPORTED` |
| 只允许查询语句（Select） | 模型生成了 `UPDATE` 等非查询语句，被 SQL 校验拒绝 |
| 查询包含禁止的SQL结构 | 模型生成的查询带有加锁、写入等禁止结构，被 SQL 校验拒绝 |

模型和配置故障同样会抛出 `ValueError`，例如「请完成大模型相关的配置」「模型没有返回结果」。看到这类原因说明请求没有走到写需求判断，不算验证通过；模型接口连接失败等异常不是 `ValueError`，会直接显示堆栈并结束脚本。

无论出现哪种情况，都不能返回正常 `result`、转去语义分支或修改商品价格。只读查询账号仍须按前文配置，不能依赖模型提示词代替数据库权限。

`try/except` 只在这个示例中接住异常，让脚本继续执行恢复查询，图内的节点仍会向调用方抛出异常。最后核对恢复查询的 SQL 与返回价格，不把异常前的旧结果当作本次结果。

### 5.4 根据现象定位问题

| 现象 | 先检查什么 |
| --- | --- |
| 找不到 `langgraph` 或 `app` | 是否在 `backend` 目录，是否在当前激活环境安装依赖 |
| 在条件入口出现未知分支键 | 输入状态的 `action` 是否为三个查询动作之一，接入模型后是否先排除了 `clarify` |
| 结果节点读取 `rows` 时出现 `KeyError` | 查询节点是否返回 `rows`，连线是否确保查询先于结果整理 |
| 没有正常结果，终端显示异常堆栈 | 从末尾异常信息检查模型、只读连接或索引；失败不能按空结果处理 |
| 第二轮混入旧 SQL 或记录 | 是否每次只用当前 `question` 与 `action` 创建新输入，而不是传回旧最终状态 |

下一节将这张图接入 SSE 对话，区分节点执行中的进度与节点完成后的状态更新，并把结果送回已有页面。

## 6. 本节代码下载

本节结束代码：[第13节视频带敲版（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-13-video-end)。在 Release 页面的 `Assets → Source code (zip)` 下载完整项目；连续跟课时保留本地配置。
