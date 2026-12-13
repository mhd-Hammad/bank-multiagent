# picks where the agent gets its tools from
# local means the bank code runs inside this process and mcp means the tools live in separate servers
# either way the result has the same shape so nothing else in the agent code cares which one it is

from .config import settings


# the tools grouped by team and the keys are accounts transactions and service
def load_toolset() -> dict[str, list]:
    if settings.tools_mode == "mcp":
        # imported here so local mode does not need the mcp client
        from .mcp_client import mcp_toolset

        return mcp_toolset()
    from .tools import local_toolset

    return local_toolset()
