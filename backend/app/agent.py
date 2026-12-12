# this file builds the agent
# the agent is a langgraph graph with a model node and a tool node
# the model decides to answer or to call a tool then the tool result goes back to the model
# main.py imports graph from here and runs it for each chat
# later steps split this into a coordinator and sub agents

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from .config import settings
from .tools import TOOLS

# the connection to the model on aws bedrock with the tools attached
llm = ChatBedrockConverse(
    model=settings.bedrock_model_id,
    region_name=settings.aws_region,
    max_tokens=settings.max_output_tokens,
).bind_tools(TOOLS)


# the model node
# state holds the chat so far and the node adds the model reply to it
def call_model(state: MessagesState) -> dict:
    # system prompt first then the chat so far
    messages = [SystemMessage(settings.system_prompt)] + state["messages"]
    return {"messages": [llm.invoke(messages)]}


# wire the graph as start then model then either end or tools then back to model
builder = StateGraph(MessagesState)
builder.add_node("model", call_model)
builder.add_node("tools", ToolNode(TOOLS))
builder.add_edge(START, "model")
builder.add_conditional_edges("model", tools_condition)
builder.add_edge("tools", "model")
graph = builder.compile()
