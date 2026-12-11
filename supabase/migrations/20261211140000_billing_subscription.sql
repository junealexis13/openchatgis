-- Premium plan, token balance, and a usage ledger.
-- Writes go through private functions. The browser role can only read its own rows.

create schema if not exists private;

revoke all on schema private from public, anon, authenticated;
grant usage on schema private to postgres, service_role;

create table public.subscriptions (
  user_id uuid primary key references auth.users (id) on delete cascade,
  plan text not null default 'basic' check (plan in ('basic', 'premium')),
  status text not null default 'none' check (status in ('none', 'active', 'past_due', 'canceled', 'suspended')),
  stripe_customer_id text unique,
  stripe_subscription_id text unique,
  current_period_end timestamptz,
  updated_at timestamptz not null default now()
);

create table public.token_balances (
  user_id uuid primary key references auth.users (id) on delete cascade,
  remaining integer not null default 0 check (remaining >= 0),
  allowance integer not null default 0 check (allowance >= 0),
  period_end timestamptz
);

create table public.usage_events (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  created_at timestamptz not null default now(),
  kind text not null,
  tokens integer not null check (tokens >= 0),
  ok boolean not null,
  hosted boolean not null default false
);

create index usage_events_user_created_idx
  on public.usage_events (user_id, created_at desc);

create table public.billing_events (
  stripe_event_id text primary key,
  event_type text not null,
  received_at timestamptz not null default now()
);

revoke all on table public.subscriptions from public, anon, authenticated;
revoke all on table public.token_balances from public, anon, authenticated;
revoke all on table public.usage_events from public, anon, authenticated;
revoke all on table public.billing_events from public, anon, authenticated;

grant select on table public.subscriptions to authenticated;
grant select on table public.token_balances to authenticated;
grant select on table public.usage_events to authenticated;

grant select, insert, update, delete on table public.subscriptions to service_role;
grant select, insert, update, delete on table public.token_balances to service_role;
grant select, insert, update, delete on table public.usage_events to service_role;
grant select, insert, update, delete on table public.billing_events to service_role;

alter table public.subscriptions enable row level security;
alter table public.token_balances enable row level security;
alter table public.usage_events enable row level security;
alter table public.billing_events enable row level security;

alter table public.subscriptions force row level security;
alter table public.token_balances force row level security;
alter table public.usage_events force row level security;
alter table public.billing_events force row level security;

create policy subscriptions_select_own
  on public.subscriptions
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

create policy token_balances_select_own
  on public.token_balances
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

create policy usage_events_select_own
  on public.usage_events
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

create policy billing_events_deny_read
  on public.billing_events
  for select
  to authenticated
  using (false);

create or replace function private.ensure_account(p_user_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_user_id is null then
    return;
  end if;
  insert into public.subscriptions (user_id) values (p_user_id)
  on conflict (user_id) do nothing;
  insert into public.token_balances (user_id) values (p_user_id)
  on conflict (user_id) do nothing;
end;
$$;

create or replace function private.spend_tokens(
  p_user_id uuid,
  p_kind text,
  p_tokens integer,
  p_hosted boolean
)
returns table (remaining integer, event_id bigint)
language plpgsql
security definer
set search_path = ''
as $$
declare
  bal integer;
  new_id bigint;
begin
  if p_user_id is null or p_kind is null or length(btrim(p_kind)) = 0 or length(p_kind) > 80 then
    raise exception 'invalid usage';
  end if;
  if p_tokens is null or p_tokens < 0 or p_tokens > 100000 then
    raise exception 'invalid token amount';
  end if;

  perform private.ensure_account(p_user_id);

  select token_balances.remaining into bal
  from public.token_balances
  where token_balances.user_id = p_user_id
  for update;

  if p_tokens > 0 and bal < p_tokens then
    remaining := -1;
    event_id := null;
    return next;
    return;
  end if;

  if p_tokens > 0 then
    update public.token_balances
    set remaining = token_balances.remaining - p_tokens
    where token_balances.user_id = p_user_id
    returning token_balances.remaining into bal;
  end if;

  insert into public.usage_events (user_id, kind, tokens, ok, hosted)
  values (p_user_id, btrim(p_kind), p_tokens, true, coalesce(p_hosted, false))
  returning usage_events.id into new_id;

  remaining := bal;
  event_id := new_id;
  return next;
end;
$$;

create or replace function private.settle_tokens(
  p_user_id uuid,
  p_event_id bigint,
  p_ok boolean
)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  cost integer;
  was_ok boolean;
  bal integer;
begin
  if p_user_id is null or p_event_id is null then
    return 0;
  end if;

  select usage_events.tokens, usage_events.ok
    into cost, was_ok
  from public.usage_events
  where usage_events.id = p_event_id
    and usage_events.user_id = p_user_id
  for update;

  if cost is null or not was_ok then
    select token_balances.remaining into bal
    from public.token_balances
    where token_balances.user_id = p_user_id;
    return coalesce(bal, 0);
  end if;

  update public.usage_events
  set ok = coalesce(p_ok, false),
      tokens = 0
  where usage_events.id = p_event_id;

  if cost > 0 then
    update public.token_balances
    set remaining = token_balances.remaining + cost
    where token_balances.user_id = p_user_id
    returning token_balances.remaining into bal;
    return bal;
  end if;

  select token_balances.remaining into bal
  from public.token_balances
  where token_balances.user_id = p_user_id;
  return coalesce(bal, 0);
end;
$$;

create or replace function private.claim_billing_event(
  p_event_id text,
  p_event_type text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  inserted integer;
begin
  if p_event_id is null or length(btrim(p_event_id)) = 0 or length(p_event_id) > 200 then
    return false;
  end if;
  insert into public.billing_events (stripe_event_id, event_type)
  values (btrim(p_event_id), left(coalesce(p_event_type, ''), 120))
  on conflict (stripe_event_id) do nothing;
  get diagnostics inserted = row_count;
  return inserted > 0;
end;
$$;

create or replace function private.grant_allowance(
  p_user_id uuid,
  p_allowance integer,
  p_period_end timestamptz,
  p_invoice_id text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  inserted integer;
begin
  if p_user_id is null or p_invoice_id is null or length(btrim(p_invoice_id)) = 0 then
    return false;
  end if;
  if p_allowance is null or p_allowance < 0 or p_allowance > 100000 then
    raise exception 'invalid allowance';
  end if;

  insert into public.billing_events (stripe_event_id, event_type)
  values ('invoice:' || btrim(p_invoice_id), 'allowance')
  on conflict (stripe_event_id) do nothing;
  get diagnostics inserted = row_count;
  if inserted = 0 then
    return false;
  end if;

  perform private.ensure_account(p_user_id);

  update public.subscriptions
  set plan = 'premium',
      status = 'active',
      current_period_end = coalesce(p_period_end, subscriptions.current_period_end),
      updated_at = pg_catalog.now()
  where subscriptions.user_id = p_user_id;

  update public.token_balances
  set remaining = p_allowance,
      allowance = p_allowance,
      period_end = p_period_end
  where token_balances.user_id = p_user_id;

  return true;
end;
$$;

create or replace function private.save_customer(
  p_user_id uuid,
  p_customer_id text
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  saved text;
begin
  if p_user_id is null or p_customer_id is null or length(btrim(p_customer_id)) = 0 then
    return null;
  end if;
  perform private.ensure_account(p_user_id);

  update public.subscriptions
  set stripe_customer_id = btrim(p_customer_id),
      updated_at = pg_catalog.now()
  where subscriptions.user_id = p_user_id
    and subscriptions.stripe_customer_id is null
  returning subscriptions.stripe_customer_id into saved;

  if saved is not null then
    return saved;
  end if;

  select subscriptions.stripe_customer_id into saved
  from public.subscriptions
  where subscriptions.user_id = p_user_id;
  return saved;
end;
$$;

create or replace function private.set_subscription(
  p_customer_id text,
  p_subscription_id text,
  p_plan text,
  p_status text,
  p_period_end timestamptz,
  p_zero_tokens boolean
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  uid uuid;
begin
  if p_plan not in ('basic', 'premium')
     or p_status not in ('none', 'active', 'past_due', 'canceled', 'suspended') then
    raise exception 'invalid subscription state';
  end if;

  if p_customer_id is not null and length(btrim(p_customer_id)) > 0 then
    update public.subscriptions
    set stripe_subscription_id = coalesce(nullif(btrim(p_subscription_id), ''), subscriptions.stripe_subscription_id),
        plan = p_plan,
        status = p_status,
        current_period_end = coalesce(p_period_end, subscriptions.current_period_end),
        updated_at = pg_catalog.now()
    where subscriptions.stripe_customer_id = btrim(p_customer_id)
    returning subscriptions.user_id into uid;
  elsif p_subscription_id is not null and length(btrim(p_subscription_id)) > 0 then
    update public.subscriptions
    set plan = p_plan,
        status = p_status,
        current_period_end = coalesce(p_period_end, subscriptions.current_period_end),
        updated_at = pg_catalog.now()
    where subscriptions.stripe_subscription_id = btrim(p_subscription_id)
    returning subscriptions.user_id into uid;
  end if;

  if uid is null then
    return null;
  end if;

  if coalesce(p_zero_tokens, false) then
    update public.token_balances
    set remaining = 0
    where token_balances.user_id = uid;
  elsif p_period_end is not null then
    update public.token_balances
    set period_end = p_period_end
    where token_balances.user_id = uid;
  end if;

  return uid;
end;
$$;

create or replace function private.mark_past_due(p_customer_id text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_customer_id is null or length(btrim(p_customer_id)) = 0 then
    return;
  end if;
  update public.subscriptions
  set status = 'past_due',
      updated_at = pg_catalog.now()
  where subscriptions.stripe_customer_id = btrim(p_customer_id)
    and subscriptions.plan = 'premium';
end;
$$;

revoke all on function private.ensure_account(uuid) from public, anon, authenticated;
revoke all on function private.spend_tokens(uuid, text, integer, boolean) from public, anon, authenticated;
revoke all on function private.settle_tokens(uuid, bigint, boolean) from public, anon, authenticated;
revoke all on function private.claim_billing_event(text, text) from public, anon, authenticated;
revoke all on function private.grant_allowance(uuid, integer, timestamptz, text) from public, anon, authenticated;
revoke all on function private.save_customer(uuid, text) from public, anon, authenticated;
revoke all on function private.set_subscription(text, text, text, text, timestamptz, boolean) from public, anon, authenticated;
revoke all on function private.mark_past_due(text) from public, anon, authenticated;

grant execute on function private.ensure_account(uuid) to postgres, service_role;
grant execute on function private.spend_tokens(uuid, text, integer, boolean) to postgres, service_role;
grant execute on function private.settle_tokens(uuid, bigint, boolean) to postgres, service_role;
grant execute on function private.claim_billing_event(text, text) to postgres, service_role;
grant execute on function private.grant_allowance(uuid, integer, timestamptz, text) to postgres, service_role;
grant execute on function private.save_customer(uuid, text) to postgres, service_role;
grant execute on function private.set_subscription(text, text, text, text, timestamptz, boolean) to postgres, service_role;
grant execute on function private.mark_past_due(text) to postgres, service_role;
