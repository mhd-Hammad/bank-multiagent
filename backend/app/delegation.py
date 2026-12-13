# this file lets the coordinator call the specialist agents as tools
# a delegate runs one agent on one short task and hands back a report in a fixed shape
# the agent never sees the whole chat and a failed or slow agent never raises
# it reports error instead so the coordinator can still answer the other parts of the question

import contextvars
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as AgentTimeout
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from .config import settings
from .context import customer_of, run_config

log = logging.getLogger("bank_agent")

# the coordinator writes the task so its size is capped like any other input
MAX_TASK_CHARS = 1000


# what an agent hands back to the coordinator
# status is how the work ended and data is what the bank tools returned
class AgentReport(BaseModel):
    agent: str
    status: Literal["ok", "error", "needs_confirmation", "no_tool_used"]
    answer: str
    data: list = []


# the one argument every delegate takes
class Task(BaseModel):
    task: str = Field(description="One short task with every detail the agent needs. The agent already knows who the customer is.")


# plain text out of a model message that may hold a string or a list of blocks
def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


# turns what the agent did into a report
# the status comes from the last tool result and not from what the agent says about itself
def report_from_messages(agent: str, messages: list) -> AgentReport:
    results = []
    for m in messages:
        if isinstance(m, ToolMessage):
            try:
                results.append(json.loads(m.content))
            except (TypeError, ValueError):
                results.append({"ok": False, "error": "unreadable_tool_result"})

    answer = ""
    for m in reversed(messages):
        if isinstance(m, AIMessage):
            answer = text_of(m.content).strip()
            break

    if not results:
        status = "no_tool_used"
    else:
        last = results[-1]
        payload = last.get("data")
        asks = last.get("error") == "needs_confirmation" or (isinstance(payload, dict) and payload.get("needs_confirmation"))
        status = "needs_confirmation" if asks else ("ok" if last.get("ok") else "error")

    data = []
    for r in results:
        if r.get("ok"):
            data.append(r.get("data"))
        else:
            item = {"error": r.get("error"), "message": r.get("message")}
            if "will_do" in r:
                item["will_do"] = r["will_do"]
            data.append(item)
    return AgentReport(agent=agent, status=status, answer=answer, data=data)


# runs the agent in its own thread so a stuck call can be given up on
# the context is copied so the streaming and tracing of the parent run still reach the agent
def run_agent(agent, task: str, customer_id: str) -> dict:
    context = contextvars.copy_context()
    pool = ThreadPoolExecutor(max_workers=1)
    # the signed in customer is handed on through the config and never through the task text the model writes
    future = pool.submit(
        context.run,
        agent.invoke,
        {"messages": [HumanMessage(task)]},
        run_config(customer_id, recursion_limit=settings.worker_recursion_limit),
    )
    try:
        return future.result(timeout=settings.agent_timeout_seconds)
    finally:
        # a thread that timed out cannot be stopped so it is left to finish in the background
        pool.shutdown(wait=False)


# builds the tool the coordinator calls to reach one agent
def make_delegate(name: str, agent, description: str) -> StructuredTool:
    def delegate(task: str, config: RunnableConfig) -> str:
        started = time.time()
        task = (task or "").strip()
        if not task or len(task) > MAX_TASK_CHARS:
            report = AgentReport(agent=name, status="error", answer="The task was empty or too long.")
        else:
            try:
                out = run_agent(agent, task, customer_of(config))
                report = report_from_messages(name, out["messages"])
            except AgentTimeout:
                log.warning("agent %s timed out after %ss", name, settings.agent_timeout_seconds)
                report = AgentReport(agent=name, status="error", answer="The agent took too long to answer.")
            except Exception:
                # details stay in the server log and the coordinator gets a plain message
                log.exception("agent %s failed", name)
                report = AgentReport(agent=name, status="error", answer="The agent could not finish the task.")
        log.info("agent %s finished status=%s in %.1fs", name, report.status, time.time() - started)
        return report.model_dump_json()

    return StructuredTool.from_function(func=delegate, name=f"ask_{name}", description=description, args_schema=Task)
