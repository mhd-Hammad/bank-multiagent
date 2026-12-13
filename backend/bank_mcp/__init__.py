# the three mcp servers that hold the bank tools
# accounts reads balances and transactions reads payments and writes statement requests and service changes address cheque book and kyc
# each server runs as its own process with its own token and its own smallest database and fineract logins
# the agent calls them over http and holds none of the bank passwords
# start them with scripts/run_mcp_servers.py
