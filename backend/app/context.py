# how the signed in customer reaches the tools
# the api puts the customer id into the run config after it has checked the token
# the model never sees it and has no way to set it
# a tool reads it from the config it is given and a tool call that has none gets an empty id and the bank refuses it

from langchain_core.runnables import RunnableConfig

KEY = "customer_id"


# the config for one chat run
def run_config(customer_id: str, **extra) -> dict:
    return {"configurable": {KEY: customer_id}, **extra}


# the customer of this run or an empty text when there is none
def customer_of(config: RunnableConfig | None) -> str:
    return ((config or {}).get("configurable") or {}).get(KEY) or ""
