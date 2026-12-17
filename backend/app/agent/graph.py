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
