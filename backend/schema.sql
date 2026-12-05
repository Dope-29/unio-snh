create schema if not exists extensions;
create extension if not exists vector with schema extensions;

create table if not exists users (
 id bigint generated always as identity primary key,
 first_name text not null, last_name text not null,
 email text not null unique,
 password_salt bytea not null, password_hash bytea not null,
 created_at timestamptz not null default now()
);
create table if not exists auth_sessions (
 token_hash bytea primary key,
 user_id bigint not null references users(id) on delete cascade,
 expires_at timestamptz not null, created_at timestamptz not null default now()
);
create index if not exists ix_auth_sessions_user on auth_sessions(user_id);

create table if not exists requests (
 id uuid primary key, created_at timestamptz not null default now(),
 user_id bigint references users(id) on delete set null,
 query_text text not null, query_hash text not null,
 modality text not null default 'text', features jsonb, complexity real,
 risk text check (risk in ('normal','high')), graph jsonb,
 params_version integer, final_answer text,
 final_decision text check (final_decision in ('accept','abstain','cached','error')),
 confidence real, escalations integer not null default 0, total_latency_ms integer
);
create table if not exists node_runs (
 id bigint generated always as identity primary key,
 request_id uuid not null references requests(id) on delete cascade,
 node_id text not null, node_type text not null, tier text,
 depends_on jsonb not null default '[]',
 status text not null check (status in ('ok','error','skipped')),
 output_text text, latency_ms integer, error text, unique(request_id,node_id)
);
create table if not exists model_calls (
 id bigint generated always as identity primary key, created_at timestamptz not null default now(),
 request_id uuid references requests(id) on delete cascade, node_id text,
 role text not null, provider text not null, model_id text not null,
 input_tokens integer not null default 0, output_tokens integer not null default 0,
 latency_ms integer not null default 0, cost_usd numeric(12,8) not null default 0,
 status text not null, error text
);
create index if not exists ix_calls_req on model_calls(request_id);
create index if not exists ix_calls_model on model_calls(model_id,created_at);
create table if not exists decisions (
 id bigint generated always as identity primary key,
 request_id uuid not null references requests(id) on delete cascade,
 step integer not null, tier text, signals jsonb not null, confidence real not null,
 threshold real not null, action text not null check(action in ('accept','verify','escalate','abstain')),
 reason text not null, unique(request_id,step)
);
create table if not exists feedback (
 request_id uuid primary key references requests(id) on delete cascade,
 rating smallint not null check(rating in (-1,1)), created_at timestamptz not null default now()
);
create table if not exists documents (
 id bigint generated always as identity primary key, name text not null,
 sha256 text not null unique, created_at timestamptz not null default now()
);
create table if not exists chunks (
 id bigint generated always as identity primary key,
 document_id bigint not null references documents(id) on delete cascade,
 page integer, content text not null, embedding extensions.vector(384) not null,
 tsv tsvector generated always as (to_tsvector('english',content)) stored
);
create index if not exists ix_chunks_doc on chunks(document_id);
create index if not exists ix_chunks_tsv on chunks using gin(tsv);
create table if not exists response_cache (
 cache_key text primary key, answer text not null, confidence real not null,
 created_at timestamptz not null default now(), expires_at timestamptz not null
);
create table if not exists router_params (
 version integer primary key, created_at timestamptz not null default now(),
 params jsonb not null, note text, active boolean not null default false
);
create unique index if not exists ux_one_active on router_params(active) where active;
create table if not exists eval_items (
 id text primary key, category text not null,
 split text not null check(split in ('calib','test')), question text not null,
 gold text not null, risk text not null default 'normal'
);
create table if not exists eval_outputs (
 item_id text not null references eval_items(id), role text not null,
 sample_no integer not null, answer text not null, correct boolean,
 input_tokens integer not null, output_tokens integer not null,
 latency_ms integer not null, cost_usd numeric(12,8) not null,
 primary key(item_id,role,sample_no)
);
create table if not exists eval_results (
 run_id text not null, policy text not null, params_version integer,
 item_id text not null references eval_items(id), correct boolean not null,
 abstained boolean not null, calls integer not null, tokens integer not null,
 latency_ms integer not null, cost_usd numeric(12,8) not null,
 primary key(run_id,policy,item_id)
);

