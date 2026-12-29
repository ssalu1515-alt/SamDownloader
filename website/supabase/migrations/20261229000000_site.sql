-- samz.sabrothers.dev: download counts, feedback, email list and user profiles.
-- Visitors never touch the tables directly: they call the functions below, and only
-- signed-in people can read anything (their own profile). Read the rest in the dashboard.

create table public.downloads (
  day date not null default (now() at time zone 'utc')::date,
  platform text not null,
  version text not null,
  count bigint not null default 0,
  primary key (day, platform, version)
);

create table public.feedback (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  kind text not null check (kind in ('bug', 'idea', 'other')),
  message text not null check (char_length(message) between 5 and 4000),
  reply_email text check (char_length(reply_email) <= 254)
);
create index feedback_created_at on public.feedback (created_at);

create table public.subscribers (
  email text primary key check (char_length(email) <= 254),
  created_at timestamptz not null default now()
);
create index subscribers_created_at on public.subscribers (created_at);

create table public.profiles (
  id uuid primary key references auth.users (id) on delete cascade,
  display_name text not null default '' check (char_length(display_name) <= 60),
  wants_updates boolean not null default false,
  created_at timestamptz not null default now()
);

alter table public.downloads enable row level security;
alter table public.feedback enable row level security;
alter table public.subscribers enable row level security;
alter table public.profiles enable row level security;

revoke all on public.downloads, public.feedback, public.subscribers, public.profiles from anon, authenticated;
grant select on public.profiles to authenticated;
grant update (display_name, wants_updates) on public.profiles to authenticated;

create policy "read own profile" on public.profiles for select to authenticated
  using ((select auth.uid()) = id);
create policy "change own profile" on public.profiles for update to authenticated
  using ((select auth.uid()) = id) with check ((select auth.uid()) = id);

create function public.count_download(p_platform text, p_version text) returns void
language plpgsql security definer set search_path = '' as $$
declare today date := (now() at time zone 'utc')::date;
begin
  if p_platform is null or p_version is null
     or p_platform not in ('windows', 'mac-apple', 'mac-intel', 'android', 'android-older', 'android-universal', 'ios')
     or p_version !~ '^\d{1,3}\.\d{1,3}\.\d{1,3}$' then
    raise exception 'unknown download' using errcode = '22023';
  end if;
  update public.downloads d set count = d.count + 1
    where d.day = today and d.platform = p_platform and d.version = p_version;
  if found then return; end if;
  -- A day has a handful of real combinations; made-up versions can't fill the table.
  if (select count(*) from public.downloads d where d.day = today) >= 50 then return; end if;
  insert into public.downloads as d (day, platform, version, count) values (today, p_platform, p_version, 1)
    on conflict (day, platform, version) do update set count = d.count + 1;
end $$;

create function public.send_feedback(p_kind text, p_message text, p_email text default null) returns void
language plpgsql security definer set search_path = '' as $$
declare mail text := nullif(lower(trim(p_email)), '');
begin
  if mail is not null and mail !~ '^[^\s@]+@[^\s@]+\.[^\s@]+$' then
    raise exception 'invalid email' using errcode = '22023';
  end if;
  if (select count(*) from public.feedback where created_at > now() - interval '1 hour') >= 100 then
    raise exception 'too many messages' using errcode = '54000';
  end if;
  insert into public.feedback (kind, message, reply_email) values (p_kind, trim(p_message), mail);
end $$;

-- Says nothing about whether the address was already on the list.
create function public.subscribe(p_email text) returns void
language plpgsql security definer set search_path = '' as $$
declare mail text := lower(trim(p_email));
begin
  if mail is null or mail !~ '^[^\s@]+@[^\s@]+\.[^\s@]+$' then
    raise exception 'invalid email' using errcode = '22023';
  end if;
  if (select count(*) from public.subscribers where created_at > now() - interval '1 hour') >= 200 then
    raise exception 'too many sign-ups' using errcode = '54000';
  end if;
  insert into public.subscribers (email) values (mail) on conflict do nothing;
end $$;

create function public.delete_my_account() returns void
language plpgsql security definer set search_path = '' as $$
begin
  if auth.uid() is null then raise exception 'not signed in' using errcode = '42501'; end if;
  delete from auth.users where id = auth.uid();
end $$;

create function public.make_profile() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, display_name)
    values (new.id, left(coalesce(new.raw_user_meta_data ->> 'display_name', ''), 60));
  return new;
end $$;
create trigger make_profile after insert on auth.users for each row execute function public.make_profile();

revoke execute on function public.count_download(text, text), public.send_feedback(text, text, text),
  public.subscribe(text), public.delete_my_account(), public.make_profile() from public, anon, authenticated;
grant execute on function public.count_download(text, text), public.send_feedback(text, text, text),
  public.subscribe(text) to anon, authenticated;
grant execute on function public.delete_my_account() to authenticated;
