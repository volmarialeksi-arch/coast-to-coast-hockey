-- =====================================================================================
-- TEST ONLY. Do NOT run this on a real Supabase project.
-- Builds a small imitation of what a hosted Supabase database looks like (roles, the auth
-- schema, auth.uid()/auth.jwt(), and Supabase's permissive default privileges in "public"),
-- so the real install/hardening scripts can be tested on a plain PostgreSQL server.
-- =====================================================================================
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'anon')          then create role anon nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin noinherit; end if;
  if not exists (select 1 from pg_roles where rolname = 'service_role')  then create role service_role nologin noinherit bypassrls; end if;
  if not exists (select 1 from pg_roles where rolname = 'supabase_auth_admin') then create role supabase_auth_admin nologin noinherit; end if;
  -- the role migrations run as on hosted Supabase: not a superuser, but bypasses RLS and owns objects
  if not exists (select 1 from pg_roles where rolname = 'supa_owner')    then create role supa_owner login createrole bypassrls; end if;
end $$;

grant anon, authenticated, service_role, supabase_auth_admin to postgres;
grant create on database postgres to supa_owner;

create schema if not exists auth;
create schema if not exists extensions;

create table if not exists auth.users (
  id uuid primary key default gen_random_uuid(),
  aud text default 'authenticated', role text default 'authenticated',
  email text, encrypted_password text,
  email_confirmed_at timestamptz, created_at timestamptz default now(), updated_at timestamptz default now(),
  last_sign_in_at timestamptz,
  raw_app_meta_data jsonb default '{}'::jsonb, raw_user_meta_data jsonb default '{}'::jsonb,
  is_anonymous boolean not null default false, banned_until timestamptz, deleted_at timestamptz
);
create unique index if not exists users_email_key on auth.users (lower(email)) where email is not null;
create table if not exists auth.identities (
  id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users(id) on delete cascade,
  provider text not null, provider_id text not null, identity_data jsonb default '{}'::jsonb,
  created_at timestamptz default now(), unique (provider, provider_id)
);
create table if not exists auth.sessions (
  id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz default now(), updated_at timestamptz default now(), not_after timestamptz
);
create table if not exists auth.refresh_tokens (
  id bigserial primary key, token text unique not null, user_id uuid not null,
  session_id uuid references auth.sessions(id) on delete cascade, revoked boolean not null default false,
  parent text, created_at timestamptz default now()
);

create or replace function auth.uid() returns uuid language sql stable as $$
  select coalesce(nullif(current_setting('request.jwt.claim.sub', true), ''),
                  (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub'))::uuid $$;
create or replace function auth.role() returns text language sql stable as $$
  select coalesce(nullif(current_setting('request.jwt.claim.role', true), ''),
                  (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role'))::text $$;
create or replace function auth.jwt() returns jsonb language sql stable as $$
  select coalesce(nullif(current_setting('request.jwt.claim', true), ''),
                  nullif(current_setting('request.jwt.claims', true), ''))::jsonb $$;

grant usage on schema auth to anon, authenticated, service_role, supabase_auth_admin;
grant execute on function auth.uid(), auth.role(), auth.jwt() to anon, authenticated, service_role, supabase_auth_admin;
-- the migration role can read auth tables (as "postgres" can on a hosted project)
grant usage on schema auth to supa_owner;
grant all on all tables in schema auth to supa_owner;   -- hosted Supabase: the postgres role can reference/read auth tables

-- Supabase's classic permissive defaults for objects created in "public": this is exactly the
-- situation the hardening has to be safe in.
grant usage on schema public to anon, authenticated, service_role;
grant create on schema public to supa_owner;
alter default privileges for role supa_owner in schema public grant all on tables to anon, authenticated, service_role;
alter default privileges for role supa_owner in schema public grant all on functions to anon, authenticated, service_role;
alter default privileges for role supa_owner in schema public grant all on sequences to anon, authenticated, service_role;
