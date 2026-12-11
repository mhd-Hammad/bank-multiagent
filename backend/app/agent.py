# this file builds the agent
# the agent is a langgraph graph with one node that calls the model
# main.py imports graph from here and runs it for each chat
# later steps add tools and more nodes in this file

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from .config import settings

# the connection to the model on aws bedrock
llm = ChatBedrockConverse(
    model=settings.bedrock_model_id,
    region_name=settings.aws_region,
    max_tokens=settings.max_output_tokens,
)


# the one node of the graph
# state holds the chat so far and the node adds the model reply to it
def call_model(state: MessagesState) -> dict:
    # system prompt first then the chat so far
    messages = [SystemMessage(settings.system_prompt)] + state["messages"]
    return {"messages": [llm.invoke(messages)]}


# wire the graph as start then model then end
# later steps add nodes here
builder = StateGraph(MessagesState)
builder.add_node("model", call_model)
builder.add_edge(START, "model")
builder.add_edge("model", END)
graph = builder.compile()
