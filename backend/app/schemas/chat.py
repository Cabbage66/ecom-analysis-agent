# 声明消息角色的固定可选值
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# 描述一条历史消息的角色和内容
class ChatMessage(BaseModel):
    """前端提交的一条历史消息。"""

    role: Literal["user", "assistant"] = Field(description="消息来源")
    content: str = Field(max_length=2000, description="历史文本")


class ChatRequest(BaseModel):
    """当前问题与近期历史消息。"""

    question: str = Field(min_length=1, max_length=1000, description="用户问题")
    # 随本轮问题接收此前的消息
    history: list[ChatMessage] = Field(
        default_factory=list, max_length=10, description="最近对话"
    )


# 描述模型对本轮问题的处理决定
class QuestionDecision(BaseModel):
    """描述模型对本轮问题的处理决定,可查询的问题或需要用户补充的信息。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    action: Literal["sql", "semantic_product", "semantic_review", "clarify"] = Field(
        description="查询方式或澄清"
    )
    text: str = Field(min_length=1, description="完整问题或澄清提示")
