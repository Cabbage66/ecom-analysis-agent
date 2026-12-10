# 08. 手写相似度算法与语义检索

[课程目录](README.md) · [HTML 版本](../HTML/lesson-08.html) · [原课程页面](https://ai.codenice.cn/learn/ecom-analysis-agent/2ed630ce7d594bd684781d04ac7c8b39?pane=note)

上一节已完成向量模型调用与索引建立。本节手写余弦相似度算法，将问题转换成向量，比较候选向量并排序，返回业务 ID 与分数。数据库回查和页面接入留到第 9 节。

开始前确认已有以下内容：

| 文件或数据 | 本节复用内容 |
| --- | --- |
| `app/services/embedding_service.py` | `embed_texts()`，继续使用同一向量模型 |
| `app/services/semantic_service.py` | `INDEX_PATH`、数据库导入及 `rebuild_index()` |
| `data/semantic_index.json` | 商品与评价的定位信息和向量 |

本节只新增 `cosine_similarity()` 和 `search_ids()`，先验证算法，再检索商品与评价的候选 ID。沿用第 7 节的模型与索引，不重新建立索引。

## 1. 检索新增概念与准备

### 1.1 先理解检索新增概念

| 概念 | 本节含义 |
| --- | --- |
| 余弦相似度 | 比较向量方向的接近程度，通常分数越大越相近 |
| Top K | 排序后取前 K 条，本节 K 为 5，便于检查候选 |

相似度的原理只看方向：问题与每条记录各转成一个向量，比较两个向量的夹角。夹角越小分数越高，向量本身的长短不参与比较。

![余弦相似度：向量夹角与长度的关系](assets/image-029aeb7c05a5aa3c.webp)

蓝色是问题向量，绿色是某条记录的向量，橙色弧线标出两者的夹角 `θ`：`θ` 越小，`cos` 值越接近 1。灰色虚线是同一方向但更长的向量，它与绿色向量得到相同分数，说明长短不影响结果；`θ` 接近 90° 时分数接近 0，方向相反时接近 -1。

同一条记录换个说法但意思不变，夹角仍然小，分数依然高——这就是用向量检索而不是用关键字匹配的原因。

相似度不是答案正确的概率，不把 `0.8` 表示为“80% 正确”。本节返回最相近候选，不设置未经验证的统一阈值。原理参考 [向量指南](https://developers.openai.com/api/docs/guides/embeddings)。

![第08节图解 1](assets/diagram-08-01.svg)

### 1.2 追加导入与常量

在已有 `backend/app/services/semantic_service.py` 导入区域补充：

```python
from math import sqrt  # 计算向量长度时开平方。
```

`json`、`text`、`settings`、数据库会话与 `embedding_service` 模块已由第 7 节导入，不重复添加；调用向量函数沿用第 7 节的模块写法 `embedding_service.embed_texts(...)`。在已有常量后补充：

```python
TOP_K = 5  # 每次展示最多五条候选，便于检查相关性。
```

以下所有检索函数都追加到同一个文件，保留原来的 `rebuild_index()`。

## 2. 按相似度寻找业务 ID

在同一个 `semantic_service.py` 末尾追加下面两个函数。

`cosine_similarity()` 计算两个向量的相似度。`search_ids()` 依次完成类型过滤、模型一致性检查、问题向量化、打分、排序和截取，避免混用不同类型或不同模型的向量。

余弦相似度的计算分三步：对应数字相乘并求和，计算两个向量的长度，再用前者除以两个长度的乘积。`sqrt` 计算平方根；这里只理解它用于计算向量长度即可。两个向量必须来自同一模型且维度相同，否则数字的位置没有可比性。

写成公式就是两个向量的点积除以各自长度的乘积：

```latex
cos(a, b) = (a · b) / (|a| × |b|)
          = (Σ aᵢ·bᵢ) / (√(Σ aᵢ²) × √(Σ bᵢ²))
```

`a`、`b` 是两个等长向量；`a · b` 是点积，即对应位置相乘再求和；`|a|` 是向量长度，各元素平方求和后开平方。结果介于 -1 与 1 之间，越接近 1 表示方向越接近。下面的代码按这三步依次实现：`dot` 是点积，`left_length`、`right_length` 是两个长度，最后一行做除法。

```python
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
```

`reverse=True` 表示从大到小排序；`hits[:TOP_K]` 取前五条。同一个数字 ID 可以同时存在于商品表与评价表，所以必须先用 `kind` 区分类型。

先用终端查看排序，不急着接入页面：

```powershell
python -c "from app.services import semantic_service; print(semantic_service.search_ids('香味清淡、不刺鼻的评价', 'review'))"
python -c "from app.services import semantic_service; print(semantic_service.search_ids('适合日常清洁的商品', 'product'))"
python -c "from app.services import semantic_service; print(semantic_service.search_ids('打字的机械键盘', 'product'))"
```

返回结构示意如下，ID 和分数不代表实际运行结果：

```text
[{'id': 10, 'score': 0.5678108941625425}, {'id': 14, 'score': 0.3714523099154067}...]
```

本节返回“最相近的候选”，即使问题与所有数据都不相关，也可能返回五条。因此不能把它描述成“符合全部条件的查询结果”。本节检查候选排序；第 9 节回查原文后，再判断内容是否相关。后续有标注样本后，再评估阈值与精确过滤。

## 3. 算法与检索验收

在 `backend` 目录打开终端，激活已有虚拟环境，先用简单向量验证算法。这组输入不调用向量服务：

```powershell
.\.venv\Scripts\Activate.ps1
python -c "from app.services import semantic_service; print(semantic_service.cosine_similarity([1.0, 0.0], [1.0, 0.0])); print(semantic_service.cosine_similarity([1.0, 0.0], [0.0, 1.0]))"
```

应依次得到 `1.0` 和 `0.0`：前者方向相同，后者两个方向垂直。这个例子帮助检查公式，不表示真实业务问题的分数。

再执行本节第 2 部分的 `search_ids()` 命令，分别检查商品和评价候选：

| 检查项 | 应观察到的结果 |
| --- | --- |
| 商品或评价检索 | 返回该类型候选的 `id` 与 `score`，最多五条 |
| 顺序 | 分数从高到低；并列分数不要求唯一排序 |
| 空问题 | 抛出明确的 `ValueError`，不调用向量服务 |
| 索引与模型不一致 | 提示重建索引，不比较不同模型的向量 |
| 向量长度不一致或零向量 | 算法拒绝计算，避免无效比较或除零 |

ID 和分数随数据及模型变化，不作为固定答案。本节没有读取原始商品或评价，因此返回的是候选 ID，不是业务明细。

索引不存在时，返回第 7 节建立索引；接口错误先核对地址、密钥和模型；维度不一致则检查是否更换模型或修改索引。算法与候选排序通过后，第 9 节再回查原始记录并接入页面。

## 4. 本节代码下载

本节结束代码：[lesson-08-end（Release）私有仓库](https://github.com/codenice-ai-org/ecom-analysis-agent/releases/tag/lesson-08-end)。在 Release 页面的 **Assets → Source code (zip)** 下载完整项目。
