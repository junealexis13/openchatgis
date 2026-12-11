-- openChatGIS is free. Drop plans, token balances, usage charges, and checkout records.

drop table if exists public.maya_checkouts cascade;
drop table if exists public.usage_events cascade;
drop table if exists public.token_balances cascade;
drop table if exists public.billing_events cascade;
drop table if exists public.subscriptions cascade;

drop schema if exists private cascade;
