# what the model reads to decide when to use each tool
# the local tools and the mcp servers both take their descriptions from here
# so the model sees the same words whichever way the tools are served

DESCRIPTIONS = {
    "get_balance": (
        "Get the current balance of every account the customer has. "
        "Use for questions about balance or how much money they have."
    ),
    "get_transactions": (
        "List the newest transactions first with date, amount, channel, description and a flag status if the transaction was flagged as suspicious. "
        "Use for questions about recent debits, credits or a specific payment. "
        "account_ending is the last four digits and is only needed when the customer has several accounts. "
        "Set flagged_only to true to list only the transactions that were flagged as suspicious, however old they are. "
        "Use it when the customer asks about a flagged or suspicious transaction."
    ),
    "request_statement": "Request an account statement for a date range. Dates must be written as YYYY-MM-DD. delivery is email or download.",
    "change_address": (
        "Change the address the bank holds for the customer. Needs the new street address, city and six digit postcode. "
        "First call with confirmed false so the customer can check the details. "
        "Call again with confirmed true only after they agree."
    ),
    "request_cheque_book": (
        "Order a new cheque book of 10, 25 or 50 leaves. It is sent to the address on file which may be outdated. "
        "First call with confirmed_address false to see the address on file and ask the customer to confirm it. "
        "Call again with confirmed_address true only after the customer confirms. "
        "If the address is wrong use change_address first."
    ),
    "update_kyc_document": (
        "Add or replace a KYC document number. document_type is PAN, Aadhaar or Passport. "
        "First call with confirmed false so the customer can check it. "
        "Call again with confirmed true only after they agree."
    ),
}
