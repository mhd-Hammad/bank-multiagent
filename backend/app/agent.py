# this file builds the agents
# routed mode is a router that picks one team and then that team's agent answers
# single mode is the step 2 agent that holds every tool and it stays as the baseline for the evals
# each agent is a model node that may call its own tools in a loop until it has an answer
# main.py imports graph from here and runs it for each chat

import logging
from datetime import date
from typing import Literal

from botocore.config import Config
from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel

from . import prompts
from .config import settings
from .tools import ACCOUNT_TOOLS, SERVICE_TOOLS, TOOLS, TRANSACTION_TOOLS

log = logging.getLogger("bank_agent")


# the chat so far plus the team the router picked
class AgentState(MessagesState):
    team: str


# what the router must answer with
class Route(BaseModel):
    team: Literal["accounts", "transactions", "service", "general"]


# a connection to bedrock for one agent and a different model can be set per agent
def make_llm(name: str, max_tokens: int | None = None) -> ChatBedrockConverse:
    return ChatBedrockConverse(
        model=settings.model_overrides.get(name, settings.bedrock_model_id),
        region_name=settings.aws_region,
        max_tokens=max_tokens or settings.max_output_tokens,
        # adaptive retries slow down by themselves when bedrock says too many requests
        config=Config(retries={"max_attempts": 8, "mode": "adaptive"}, read_timeout=60, connect_timeout=10),
    )


# adds one agent to the graph as a model node and a tools node that loop until the model stops calling tools
# the model node is named name_model and main.py streams only nodes with that ending to the customer
def add_agent(builder: StateGraph, name: str, tools: list, prompt: str) -> None:
    llm = make_llm(name)
    model = llm.bind_tools(tools) if tools else llm

    # the model node reads the chat and adds its reply
    def call_model(state: AgentState) -> dict:
        system = SystemMessage(f"{prompt} Today's date is {date.today().isoformat()}.")
        return {"messages": [model.invoke([system] + state["messages"])]}

    builder.add_node(f"{name}_model", call_model)
    if not tools:
        builder.add_edge(f"{name}_model", END)
        return

    # go to the tools when the model asked for one and finish when it did not
    def next_step(state: AgentState) -> str:
        return f"{name}_tools" if state["messages"][-1].tool_calls else END

    builder.add_node(f"{name}_tools", ToolNode(tools))
    builder.add_conditional_edges(f"{name}_model", next_step, [f"{name}_tools", END])
    builder.add_edge(f"{name}_tools", f"{name}_model")


# the router reads the recent chat and picks one team
# it has no tools and it never writes to the customer
def make_router():
    router_llm = make_llm("router", max_tokens=60).with_structured_output(Route)

    def route(state: AgentState) -> dict:
        recent = state["messages"][-settings.router_history_messages :]
        # the model needs a conversation that starts with the customer
        while recent and not isinstance(recent[0], HumanMessage):
            recent = recent[1:]
        # a failure here is not hidden as a general answer so main.py shows the normal error
        decision = router_llm.invoke([SystemMessage(prompts.ROUTER)] + recent)
        if decision is None:
            raise RuntimeError("router gave no answer")
        log.info("routed to %s", decision.team)
        return {"team": decision.team}

    return route


# router then one of four agents
def build_routed_graph():
    builder = StateGraph(AgentState)
    builder.add_node("router", make_router())
    add_agent(builder, "accounts", ACCOUNT_TOOLS, prompts.ACCOUNTS_PROMPT)
    add_agent(builder, "transactions", TRANSACTION_TOOLS, prompts.TRANSACTIONS_PROMPT)
    add_agent(builder, "service", SERVICE_TOOLS, prompts.SERVICE_PROMPT)
    add_agent(builder, "general", [], prompts.GENERAL_PROMPT)
    builder.add_edge(START, "router")
    teams = ["accounts", "transactions", "service", "general"]
    builder.add_conditional_edges("router", lambda state: f"{state['team']}_model", [f"{t}_model" for t in teams])
    return builder.compile()


# one agent with every tool and no router
def build_single_graph():
    builder = StateGraph(AgentState)
    add_agent(builder, "single", TOOLS, prompts.SINGLE_PROMPT)
    builder.add_edge(START, "single_model")
    return builder.compile()


graph = build_routed_graph() if settings.agent_mode == "routed" else build_single_graph()
