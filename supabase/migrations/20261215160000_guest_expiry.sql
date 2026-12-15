-- Guest access lasts 30 days from the grant. After guest_expiry, is_guest is turned off.

alter table public.profiles
  add column if not exists guest_expiry timestamptz;

comment on column public.profiles.guest_expiry is
  'When guest access ends. Set to 30 days after is_guest is granted.';

create or replace function public.handle_guest_access()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.is_guest then
      new.guest_expiry := pg_catalog.now() + interval '30 days';
    end if;
  elsif new.is_guest and not old.is_guest then
    new.guest_expiry := pg_catalog.now() + interval '30 days';
  elsif new.is_guest and new.guest_expiry is null then
    new.guest_expiry := pg_catalog.now() + interval '30 days';
  end if;

  if new.is_guest
     and new.guest_expiry is not null
     and new.guest_expiry <= pg_catalog.now() then
    new.is_guest := false;
  end if;

  return new;
end;
$$;

revoke all on function public.handle_guest_access() from public, anon, authenticated;
grant execute on function public.handle_guest_access() to service_role;

drop trigger if exists profiles_guest_access on public.profiles;
create trigger profiles_guest_access
  before insert or update on public.profiles
  for each row execute function public.handle_guest_access();

update public.profiles
set guest_expiry = pg_catalog.now() + interval '30 days'
where is_guest and guest_expiry is null;

alter table public.profiles
  drop constraint if exists profiles_guest_expiry_when_guest;

alter table public.profiles
  add constraint profiles_guest_expiry_when_guest
  check (not is_guest or guest_expiry is not null);

create index if not exists profiles_guest_expiry_idx
  on public.profiles (guest_expiry)
  where is_guest;

create extension if not exists pg_cron with schema pg_catalog;

do $$
begin
  if exists (select 1 from cron.job where jobname = 'revoke-expired-guests') then
    perform cron.unschedule('revoke-expired-guests');
  end if;
end
$$;

select cron.schedule(
  'revoke-expired-guests',
  '15 * * * *',
  $cron$
    update public.profiles
    set is_guest = false
    where is_guest
      and guest_expiry <= now()
  $cron$
);
