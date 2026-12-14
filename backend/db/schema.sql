-- our own bank tables for what fineract has no place for
-- fineract keeps customers accounts balances and transactions
-- here we keep the segment flags service requests cheque books statements and the audit log
-- everything points at fineract by its numeric ids
-- it is safe to run again because every statement checks first

create table if not exists customer_profiles (
    id                  bigint generated always as identity primary key,
    cif                 text not null unique,
    fineract_client_id  bigint not null unique,
    segment             text not null check (segment in ('standard', 'premium', 'privileged')),
    kyc_status          text not null default 'verified' check (kyc_status in ('pending', 'verified', 'expired')),
    status              text not null default 'active' check (status in ('active', 'blocked', 'closed')),
    -- when the customer last confirmed the address on file
    address_verified_on date not null,
    created_at          timestamptz not null default now()
);

create table if not exists service_requests (
    id               bigint generated always as identity primary key,
    customer_id      bigint not null references customer_profiles (id),
    request_type     text not null check (request_type in ('statement', 'change_of_address', 'cheque_book', 'kyc_update')),
    status           text not null default 'received' check (status in ('received', 'processing', 'completed', 'rejected')),
    payload          jsonb not null default '{}'::jsonb,
    -- the same key sent twice returns the first request and never makes a second
    idempotency_key  text not null,
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),
    unique (customer_id, idempotency_key)
);
create index if not exists service_requests_customer_idx on service_requests (customer_id, created_at desc);

create table if not exists cheque_books (
    id                   bigint generated always as identity primary key,
    request_id           bigint not null unique references service_requests (id),
    customer_id          bigint not null references customer_profiles (id),
    fineract_account_id  bigint not null,
    leaves               integer not null check (leaves in (10, 25, 50)),
    -- a copy of the address used so later address changes do not rewrite history
    delivery_address     text not null,
    status               text not null default 'requested' check (status in ('requested', 'dispatched', 'delivered', 'cancelled')),
    created_at           timestamptz not null default now()
);

create table if not exists statements (
    id                   bigint generated always as identity primary key,
    request_id           bigint not null unique references service_requests (id),
    customer_id          bigint not null references customer_profiles (id),
    fineract_account_id  bigint not null,
    period_start         date not null,
    period_end           date not null,
    delivery_channel     text not null check (delivery_channel in ('email', 'download')),
    status               text not null default 'pending' check (status in ('pending', 'ready', 'failed')),
    created_at           timestamptz not null default now(),
    check (period_end >= period_start)
);

create table if not exists transaction_flags (
    id                       bigint generated always as identity primary key,
    customer_id              bigint not null references customer_profiles (id),
    fineract_account_id      bigint not null,
    fineract_transaction_id  bigint not null,
    reason                   text not null,
    flagged_by               text not null check (flagged_by in ('customer', 'system')),
    status                   text not null default 'open' check (status in ('open', 'under_review', 'resolved')),
    flagged_at               timestamptz not null default now(),
    unique (fineract_account_id, fineract_transaction_id)
);

create table if not exists audit_log (
    id           bigint generated always as identity primary key,
    occurred_at  timestamptz not null default now(),
    actor        text not null,
    customer_id  bigint references customer_profiles (id),
    action       text not null,
    target       text,
    details      jsonb not null default '{}'::jsonb,
    session_id   text
);

-- the audit log can only grow so nobody can change or remove history
create or replace function audit_log_block_changes() returns trigger as $$
begin
    raise exception 'audit_log is append only';
end;
$$ language plpgsql;

drop trigger if exists audit_log_no_update on audit_log;
create trigger audit_log_no_update
    before update or delete on audit_log
    for each row execute function audit_log_block_changes();

drop trigger if exists audit_log_no_truncate on audit_log;
create trigger audit_log_no_truncate
    before truncate on audit_log
    for each statement execute function audit_log_block_changes();

-- step 6 login
-- one login per customer and the password is stored only as a slow argon2id hash with its own salt
-- after too many wrong tries locked_until stops further tries for a few minutes
create table if not exists customer_logins (
    customer_id      bigint primary key references customer_profiles (id),
    password_hash    text not null,
    failed_attempts  integer not null default 0,
    locked_until     timestamptz,
    updated_at       timestamptz not null default now()
);

-- one row per signed in browser
-- the refresh token is stored only as a hash and the one before it is kept so a reused old token can be spotted
-- a session ends when it is revoked or idle too long or older than the cap and the code checks all three
create table if not exists sessions (
    id                 uuid primary key default gen_random_uuid(),
    customer_id        bigint not null references customer_profiles (id),
    started_at         timestamptz not null default now(),
    last_activity_at   timestamptz not null default now(),
    refresh_hash       text not null unique,
    prev_refresh_hash  text,
    revoked_at         timestamptz
);
create index if not exists sessions_prev_refresh_idx on sessions (prev_refresh_hash);

-- step 7 conversation store
-- the server keeps the chat so the browser can no longer send or forge past turns
-- one conversation per login session and it lives exactly as long as the session does
create table if not exists conversations (
    id                uuid primary key default gen_random_uuid(),
    customer_id       bigint not null references customer_profiles (id),
    session_id        uuid not null unique references sessions (id) on delete cascade,
    created_at        timestamptz not null default now(),
    last_activity_at  timestamptz not null default now()
);

-- only what the customer wrote and what the assistant answered and never the raw tool results
create table if not exists messages (
    id               bigint generated always as identity primary key,
    conversation_id  uuid not null references conversations (id) on delete cascade,
    role             text not null check (role in ('user', 'assistant')),
    content          text not null,
    created_at       timestamptz not null default now()
);
create index if not exists messages_conversation_idx on messages (conversation_id, id);
-- a line written by code after the customer pressed a button carries its outcome so the page can colour it
-- a normal answer has no tone and this is safe to run again on a database that already has the table
alter table messages add column if not exists tone text check (tone in ('done', 'cancelled', 'failed'));

-- step 7 confirmation by pending action
-- a write tool only saves what it wants to do here and the customer's click decides
-- details holds the exact values needed to run it and it is wiped as soon as the action ends
-- summary is what the customer sees on the card and it never holds a full document number
create table if not exists pending_actions (
    id            uuid primary key default gen_random_uuid(),
    customer_id   bigint not null references customer_profiles (id),
    kind          text not null check (kind in ('change_of_address', 'cheque_book', 'kyc_update')),
    details       jsonb not null,
    summary       jsonb not null,
    status        text not null default 'pending'
                  check (status in ('pending', 'executing', 'done', 'failed', 'cancelled', 'expired', 'superseded')),
    created_at    timestamptz not null default now(),
    expires_at    timestamptz not null,
    decided_at    timestamptz,
    result        jsonb
);
create index if not exists pending_actions_customer_idx on pending_actions (customer_id, status);

-- step 7 limits per customer per day
-- the chat itself is deleted when a session ends so the count of conversations started lives here
-- day is the calendar day in India and one row is kept for each customer and day
create table if not exists chat_usage (
    customer_id    bigint not null references customer_profiles (id),
    day            date not null,
    conversations  integer not null default 0,
    primary key (customer_id, day)
);
