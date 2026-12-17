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
