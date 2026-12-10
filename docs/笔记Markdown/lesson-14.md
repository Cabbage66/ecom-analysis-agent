# 14. 将图执行接入SSE对话

[课程目录](README.md) · [HTML 版本](../HTML/lesson-14.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/de258ad322e742848a6e10fb86d758ff?pane=note)

第 13 节从终端传入问题和已选好的 `action`，验证了查询图的两类分支。页面上的用户只会提交问题和近期对话。例如，上一轮问过「洗衣液 2L 多少钱」，这一轮只问「它有哪些评价」，系统需要先补全商品，再决定怎样查。

**本节把问题理解接到图的入口，再用 SSE 把过程和结果送回现有页面。** 有足够信息时显示查询结果，缺少商品指代时显示澄清提示。SQL 分支还会在生成语句后发出一条进度，等校验和查询完成再返回表格。

## 1. 理清图与 SSE 的交接

一次请求从 `question` 和 `history` 开始。问题理解节点调用已有的 `context.prepare_question()`，把模型的决定写入状态。条件边读取 `action`，选择下一步。

![第14节图解 1](assets/diagram-14-01.svg)

图中的连线对应 `backend/app/agent/graph.py` 的 `build_analysis_graph()`。澄清提示由问题理解节点写入，随后直接结束。

| 模型决定 | 节点写入什么 | 图接下来做什么 |
| --- | --- | --- |
| `sql` | `action`、补全后的 `question` | 执行 SQL 查询，再整理结果 |
| `semantic_product` 或 `semantic_review` | `action`、补全后的 `question` | 检索商品或评价，再整理结果 |
| `clarify` | `action`、作为 `summary` 的澄清提示 | 直接到 `END` |

SSE 服务负责把图的进度、文字和表格转换成现有页面认识的 `status`、`token` 和 `done` 事件。图执行失败时，SSE 服务发送 `error` 并结束本轮。

## 2. 在图的入口判断动作

### 2.1 更新状态字段

在 `backend/app/agent/state.py` 的标准库导入后添加 `ChatMessage` 导入，将动作类型 `QueryAction` 改为 `AnalysisAction`：

```python
from app.schemas.chat import ChatMessage


AnalysisAction = Literal["sql", "semantic_product", "semantic_review", "clarify"]
```

将 `state.py` 中的 `AgentState` 类整体替换为：

```python
class AgentState(TypedDict, total=False):
    """声明一轮分析中各节点读写的字段。"""

    # 调用方传入原始问题和历史。
    question: str
    history: list[ChatMessage]

    # 问题理解节点写入动作。需要查询时，还会更新 question。
    action: AnalysisAction

    # 查询节点写入，结果整理节点读取。
    sql: str
    rows: list[dict[str, Any]]
    truncated: bool

    # 结果整理节点写入，调用方读取。
    result: QueryResult

    # 澄清时保存补充提示，查询结束时保存结果摘要。
    summary: str
```

调用图时只填 `question` 与 `history`。`action` 由问题理解节点写入，`result` 只在查询分支完成后出现。

### 2.2 添加问题理解节点

在 `backend/app/agent/nodes.py` 的应用模块导入区加入 `from app.agent import context`，在 `node_structured_query()` 前添加以下函数：

```python
def node_prepare_question(state: AgentState) -> AgentState:
    """结合历史理解问题，返回查询动作或澄清提示。"""
    decision = context.prepare_question(state["question"], state["history"])

    if decision.action == "clarify":
        # 澄清提示直接交给调用方显示。
        return {"action": decision.action, "summary": decision.text}

    return {"action": decision.action, "question": decision.text}
```

已有的 `prepare_question()` 在同一次模型调用里完成问题补全和动作选择。查询节点仍从 `state["question"]` 读取问题，此时读到的是可独立查询的完整问题。

### 2.3 把条件边接到新节点后面

将 `backend/app/agent/graph.py` 替换为以下内容：

```python
from langgraph.graph import END, START, StateGraph

from app.agent import nodes
from app.agent.state import AgentState, AnalysisAction


def route_query(state: AgentState) -> AnalysisAction:
    """读取问题理解节点选定的动作。"""
    return state["action"]


def build_analysis_graph():
    """连接问题理解、查询和结果整理节点，编译为可执行图。"""
    builder = StateGraph(AgentState)
    builder.add_node("prepare_question", nodes.node_prepare_question)
    builder.add_node("structured_query", nodes.node_structured_query)
    builder.add_node("semantic_query", nodes.node_semantic_query)
    builder.add_node("prepare_result", nodes.node_prepare_result)

    builder.add_edge(START, "prepare_question")
    # 问题理解写入 action 后，才能选择查询或结束。
    builder.add_conditional_edges(
        "prepare_question",
        route_query,
        {
            "sql": "structured_query",
            "semantic_product": "semantic_query",
            "semantic_review": "semantic_query",
            "clarify": END,
        },
    )
    builder.add_edge("structured_query", "prepare_result")
    builder.add_edge("semantic_query", "prepare_result")
    builder.add_edge("prepare_result", END)
    return builder.compile()
```

`START` 通过普通边执行 `prepare_question`。条件边从 `prepare_question` 出发，所以路由函数读取 `action` 时，模型的决定已经写入状态。

`stream_mode="updates"` 表示每个节点执行完后，LangGraph 发出该节点本次写入状态的字段。

在 `backend` 目录运行 `python`，逐行执行以下代码：

```python
from pprint import pprint

from app.agent import graph
from app.agent.state import AgentState

analysis_graph = graph.build_analysis_graph()
initial_state: AgentState = {"question": "ta有哪些评价", "history": []}
parts = list(analysis_graph.stream(initial_state, stream_mode="updates", version="v2"))
pprint(parts, sort_dicts=False)
```

无历史时，图预期在问题理解节点发出澄清提示后结束。提示文字以模型实际返回为准。把输出按层级展开后，可以看到：

```python
[
    {
        "type": "updates",
        "ns": (),
        "data": {
            "prepare_question": {
                "action": "clarify",
                "summary": "请补充商品名称或编号。",
            }
        },
    }
]
```

- `parts` 是 `list()` 收集到的消息列表。这个例子里只有一条消息。
- `parts[0]` 是一条完整消息，也就是后面 `for part in ...` 循环里的一个 `part`。`type` 是消息类型，`ns` 标识来源图，本节的消息来自主图，所以是 `()`。
- `parts[0]["data"]` 是这条消息的内容。对 `updates` 而言，键是节点名，值是该节点写入的字段。因此可以用 `parts[0]["data"]["prepare_question"]["action"]` 取到 `"clarify"`。

将 `initial_state` 的问题换成「不足五十块的商品」再执行最后两行，预期看到三条更新，依次来自 `prepare_question`、`structured_query` 和 `prepare_result`。这里先收集完再查看，接入 SSE 时会逐条处理。核对完输入 `exit()` 返回系统终端。

## 3. 将图的输出转换为 SSE 事件

### 3.1 在 SQL 节点执行中发送进度

`updates` 在节点返回时才输出该节点写入的字段。SQL 节点在一次执行里生成、校验并查询 SQL。要在生成之后、查询之前更新页面，就用 `custom` 发送一条进度。

在 `backend/app/agent/nodes.py` 的第三方导入区加入 `from langgraph.config import get_stream_writer`。在 `node_structured_query()` 的 `generate_sql()` 与打开数据库会话之间插入下面一行，保持四个空格缩进：

```python
    get_stream_writer()("SQL 已生成，正在校验并执行查询")
```

这条消息表示 SQL 文本已生成。语句是否通过校验以及查到几条记录，要等查询节点完成后才能确定。

### 3.2 替换对话服务

用下方代码完整替换 `backend/app/services/chat_service.py`。图在模块加载时编译一次，每次请求使用各自的输入字典。服务按 `part["type"]` 区分两类输出：

| 图的输出 | SSE 服务的处理 |
| --- | --- |
| `custom` | 将 SQL 节点发出的进度作为 `status` |
| `prepare_question` 的 `updates` | 查询动作发出选路进度，澄清动作保存提示 |
| `prepare_result` 的 `updates` | 保存查询摘要和表格 |

如果图抛出异常，服务发一条 `error` 后返回。

```python
import json
import logging
from collections.abc import Generator
from typing import Any

from openai import APIError
from pydantic import ValidationError

from app.agent import graph
from app.agent.state import AgentState
from app.schemas.chat import ChatMessage

logger = logging.getLogger(__name__)
analysis_graph = graph.build_analysis_graph()

QUERY_LABELS = {
    "sql": "SQL 查询",
    "semantic_product": "商品语义检索",
    "semantic_review": "评价语义检索",
}


def _sse(event: str, data: dict[str, Any]) -> str:
    """将事件名称和数据编码为一条 SSE 消息。"""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def stream_chat(
    question: str, history: list[ChatMessage],
) -> Generator[str, None, None]:
    """运行分析图，将执行进度和终态转换为 SSE 事件。"""
    question = question.strip()
    if not question:
        yield _sse("error", {"message": "对话内容不能为空"})
        return

    yield _sse("status", {"message": "正在理解查询问题..."})

    initial_state: AgentState = {"question": question, "history": history}
    output: AgentState = {}
    try:
        for part in analysis_graph.stream(
            initial_state, stream_mode=["custom", "updates"], version="v2",
        ):
            if part["type"] == "custom":
                yield _sse("status", {"message": part["data"]})
                continue

            updates = part["data"]
            if "prepare_question" in updates:
                decision: AgentState = updates["prepare_question"]
                action = decision["action"]
                if action == "clarify":
                    output = decision
                else:
                    if decision["question"] != question:
                        yield _sse(
                            "status",
                            {"message": f"结合上下文整理问题：{decision['question']}"},
                        )
                    yield _sse("status", {"message": f"查询方式：{QUERY_LABELS[action]}"})
            elif "prepare_result" in updates:
                output = updates["prepare_result"]

        # 等图正常结束，再发送本轮摘要和结果。
        token_event = _sse("token", {"content": output["summary"]})
        done_event = _sse("done", {"result": output.get("result")})
    except ValidationError:
        logger.exception("模型返回的问题判断格式错误")
        yield _sse("error", {"message": "问题判断结果格式不正确，请重试"})
        return
    except ValueError as exc:
        yield _sse("error", {"message": str(exc)})
        return
    except APIError:
        logger.exception("模型调用失败")
        yield _sse("error", {"message": "模型调用失败，请检查模型配置或稍后重试"})
        return
    except Exception:
        logger.exception("分析图执行失败")
        yield _sse("error", {"message": "查询失败，请稍后重试"})
        return

    yield token_event
    yield done_event
```

代码末尾先发送 `token`，前端把 `content` 追加到助手回答区。随后发送 `done`，前端保存 `result` 并将本轮标记为结束。

| 本轮结果 | `token` 发送的文字 | `done` 携带的数据 |
| --- | --- | --- |
| 查到两件商品 | 「查询完成，共查询到 2 行；统计值请查看表格。」 | `result` 是包含这两条记录的表格数据 |
| 需要澄清商品指代 | 「请补充商品名称或编号。」 | `result` 为 `null`，页面只显示澄清文字 |

在上面的 `for part in analysis_graph.stream(...)` 循环里，`part` 是 LangGraph 每次产出的一条流消息。`version="v2"` 统一了外层结构。`type` 标识消息类型，`data` 携带这条消息的内容，`ns` 标识消息来自哪一层图。本节没有子图，`ns` 为 `()`。

例如，模型把「不足五十块的商品」补全为价格查询时，`prepare_question` 节点完成后会发出类似下面的 `updates` 消息：

```python
{
    "type": "updates",
    "ns": (),
    "data": {
        "prepare_question": {
            "action": "sql",
            "question": "价格低于50元的商品有哪些",
        }
    },
}
```

`updates` 的 `data` 以节点名为键，值是该节点这次写入的字段。循环读取 `updates["prepare_question"]`，根据其中的 `action` 发送查询方式。结果整理节点完成时，同样通过 `updates["prepare_result"]` 取得摘要和表格。

在 SQL 分支里，查询节点生成语句后调用 `get_stream_writer()`，在校验和执行查询前发出这条 `custom` 消息：

```python
{
    "type": "custom",
    "ns": (),
    "data": "SQL 已生成，正在校验并执行查询",
}
```

`custom` 的 `data` 就是节点写出的进度文本。循环直接把它放进 SSE `status` 事件的 `message` 字段。[LangGraph 流式输出](https://docs.langchain.com/oss/python/langgraph/streaming)

## 4. 在页面验证进度和结果

沿用已有的模型、只读数据库和语义索引配置。在 `backend` 目录运行 `uvicorn app.main:app --reload --port 8000`，在 `frontend` 目录运行 `npm run dev`。登录后打开对话页，逐项核对结果。

| 操作 | 应看到的结果 |
| --- | --- |
| 发「不足五十块的商品」 | 过程区出现 SQL 查询方式和「SQL 已生成」的进度，结果区显示摘要和价格低于 50 的表格 |
| 发「有哪些支持降噪的蓝牙耳机？」 | 看到商品语义检索，核对候选中的「静音蓝牙耳机」及其降噪描述 |
| 发「哪些评价提到鞋子尺码偏大？」 | 看到评价语义检索，核对「轻云运动跑鞋」的评价是否提到尺码偏大 |
| 点击「新对话」后发「ta有哪些评价」 | 显示补充商品名称或编号的提示，本轮没有表格 |
| 保持同一对话，接着发「轻云运动跑鞋」 | 历史帮助模型补全「查看轻云运动跑鞋的评价」，查询结果只涉及这件商品 |

SQL 校验和查询耗时较长时，可以先看到「SQL 已生成」的进度。查询很快时，进度和表格可能同一帧出现。这时在浏览器开发者工具的「网络」面板选中 `/api/chat/stream` 请求，核对响应中「SQL 已生成」对应的 `status` 是否在 `token` 和 `done` 之前。澄清也以 `done` 结束，检查 `data` 中的 `result` 为 `null`。

要单独核对错误流，在 `backend` 目录运行 `python`，向服务传入只有空格的问题：

```python
from app.services import chat_service

print("".join(chat_service.stream_chat("   ", [])))
```

```text
event: error
data: {"message": "对话内容不能为空"}
```

空白检查发生在启动图之前，这次调用只产生一条 `error`。运行中的模型或数据库异常同样以 `error` 结束。查询正常完成但没有记录时，仍会收到带空表格数据的 `done`。

下一节将替换语义检索的索引实现。页面依旧通过本节建立的 SSE 事件接收进度、摘要与表格。

## 5. 本节代码下载

本节结束代码：[第14节视频带敲版（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-14-video-end)。在 Release 页面的 `Assets → Source code (zip)` 下载完整项目。连续跟课时保留本地配置。
