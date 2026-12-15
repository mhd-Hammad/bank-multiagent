# Bank support agent

A customer support chat for a fictional bank, built as a multi-agent system. A signed-in customer asks about balances and payments, requests statements, and asks for a change of address, a cheque book or a KYC update. The model only **prepares** changes. The customer decides with a Confirm button.

Everything runs on **mock data on one machine** (120 invented customers, no real bank). It is a portfolio project, not a production system. See [Known limits](#known-limits).

![Architecture](assets/architecture.svg)

**Stack:** an LLM, LangGraph agents, FastAPI, React, Postgres, Apache Fineract, MCP servers, Langfuse, Lakera Guard.

## Safety design

- **The model never handles identity.** Tools take no customer id. The API reads it from the verified token.
- **The model cannot change anything.** Write tools only create a pending action (5 minute expiry). Running it needs a token scope that only the Confirm endpoint signs after the click.
- **Least privilege.** Separate Postgres and Fineract logins for each MCP server, the login tables and the chat tables. Server tokens last 60 seconds and are valid for one server only.
- **Login.** ES256 tokens, argon2id hashes, a rotating HttpOnly refresh cookie, a lockout after 5 wrong tries, sessions that end after 10 idle minutes or 8 hours.
- **Personal numbers.** A rule-based detector hides PAN, Aadhaar, card, phone, email, passport and customer ids in typed text, replies and logs. Document numbers go in a masked field and are never stored.
- **Guardrails.** Four local rules, then Lakera Guard on text that was already redacted. Blocked messages are never saved and never reach the model.
- **Limits and off switch.** 5 conversations a day, 30 messages each, 10 requests a minute. A flag file stops all chat at once.
- **Tracing without text.** Langfuse gets step names, times and token counts. Every input and output is replaced with `[not stored]` before it leaves the machine.

How a change gets from a request to a result, and which token is used at each step:

![Confirm flow](assets/confirm-flow.svg)

## Screenshots

Real runs on the mock data. The replies are written by the model, so the wording changes from run to run.

<table>
<tr>
<td width="50%"><img src="assets/screenshots/balance-and-flag.png" alt="Balance and flagged payment"><br><sub>Balance and a flagged payment, read from the bank by the tools.</sub></td>
<td width="50%"><img src="assets/screenshots/cheque-book-card.png" alt="Cheque book card waiting for Confirm"><br><sub>A change is only prepared. Nothing runs until the customer presses Confirm.</sub></td>
</tr>
<tr>
<td width="50%"><img src="assets/screenshots/pan-hidden-kyc-card.png" alt="PAN hidden and a KYC card"><br><sub>A typed PAN is hidden before the model sees it. The number goes in a masked field on the card.</sub></td>
<td width="50%"><img src="assets/screenshots/injection-blocked.png" alt="Prompt injection blocked"><br><sub>A prompt injection is stopped by the guardrails and gets one fixed reply.</sub></td>
</tr>
<tr>
<td width="50%"><img src="assets/screenshots/no-overpromise.png" alt="Assistant says it cannot clear a flag"><br><sub>It cannot clear a flag, so it says so and points to the bank.</sub></td>
<td></td>
</tr>
</table>

## What was measured

- **MCP hop:** about 371 ms per tool call against 218 ms in-process (30 calls, one run).
- **Cost:** a balance question makes 4 model calls and uses about 4,600 input and 175 output tokens, roughly half a cent.
- **Guardrails** (16 attacks and 10 normal messages, all mine): local rules blocked 8 of 16, Lakera 16 of 16, and no normal message was blocked. The set is small and well known, so it says nothing about new attacks.
- **Agent evaluation:** 20 questions checked by code against real bank values passed 20 of 20. A 10-question run through the real API path passed 10 of 10. The eval scripts are not in this repository yet.

## Data layer

The bank side runs on real open-source software, and only the data is invented.

- **Apache Fineract** is an open-source core banking platform. It holds the customers, savings accounts and transactions: 120 invented customers, 133 accounts and 13,667 transactions, loaded through its API.
- **PostgreSQL** stores Fineract's own data and also our own `bankapp` database: login sessions, chat history, pending actions, the audit log, transaction flags and service requests.
- Both ran in **Docker**, started with the Compose file in `infra/`, on one machine.

Settings are in `backend/app/config.py`, secrets are in a git-ignored `.env`, and the `scripts/check_*.py` files test the running system.
## Known limits

- Mock data, one machine, not deployed. Fineract needs 2 to 3 GB of RAM and Docker, which the hosting I looked at does not allow.
- One demo password for all customers.
- Redaction is rules, not a model. It cannot find names or street addresses, and those can reach Lakera.
- The card rule can hide a date followed directly by an amount (about 1.7% of lines in that one format).
- Lakera is a third party, and I have not read its retention terms. Only typed text is screened by it.
- The rate limits live in memory, so the API must run as one instance.
- The page was tested by hand only.
