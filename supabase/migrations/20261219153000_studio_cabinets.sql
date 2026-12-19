-- Private Studio files are accessible through the authenticated API only.
create table public.studio_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  username text not null default '' check (length(username) <= 80),
  items jsonb not null default '[]' check (jsonb_typeof(items) = 'array' and jsonb_array_length(items) <= 1024),
  revision bigint not null default 0 check (revision >= 0)
);

create table public.studio_plans (
  id uuid primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  name text not null check (length(name) between 1 and 120),
  plan jsonb not null check (jsonb_typeof(plan) = 'object'),
  links jsonb not null default '[]' check (jsonb_typeof(links) = 'array'),
  revision bigint not null default 1 check (revision > 0),
  updated_at timestamptz not null default now(),
  preview_key text not null,
  root_id text,
  installed_token text,
  parent_id text
);
create index studio_plans_by_owner on public.studio_plans (user_id,workspace_id,updated_at desc);

alter table public.studio_profiles enable row level security;
alter table public.studio_plans enable row level security;
revoke all on table public.studio_profiles, public.studio_plans from public, anon, authenticated;
grant select, insert, update on table public.studio_profiles, public.studio_plans to service_role;

-- Keep the role check, revision checks, whole tree and durable receipt in one transaction.
-- A marked bin's original MPB code is its workspace-unique location code.
create or replace function public.magpie_install_studio_plan(
  target_workspace_id uuid, target_user_id uuid, target_plan_id uuid,
  expected_revision bigint, expected_bins_revision bigint,
  confirmation_token text, location_rows jsonb
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $$
declare
  saved public.studio_plans%rowtype;
  bin_revision bigint;
  root_code text := 'studio-' || target_plan_id::text;
  batch jsonb;
begin
  perform 1 from public.workspace_members
    where workspace_id=target_workspace_id and user_id=target_user_id
      and role in ('owner','admin','member')
    for share;
  if not found then
    return jsonb_build_object('error','forbidden');
  end if;

  select * into saved from public.studio_plans
    where id=target_plan_id and workspace_id=target_workspace_id and user_id=target_user_id
    for update;
  if not found or saved.revision is distinct from expected_revision then
    return jsonb_build_object('error','stale');
  end if;
  if saved.root_id is not null then
    if saved.installed_token is distinct from confirmation_token then
      return jsonb_build_object('error','stale');
    end if;
    return jsonb_build_object('root_id', saved.root_id, 'created', false);
  end if;

  insert into public.studio_profiles(user_id) values (target_user_id)
    on conflict (user_id) do nothing;
  select revision into bin_revision from public.studio_profiles where user_id=target_user_id for share;
  if expected_bins_revision is distinct from bin_revision then
    return jsonb_build_object('error','stale');
  end if;
  if jsonb_typeof(location_rows) is distinct from 'array'
     or jsonb_array_length(location_rows) not between 1 and 3613
     or (location_rows->0->>'local_code') is distinct from root_code
     or (location_rows->0->>'type') is distinct from 'cabinet'
     or confirmation_token is null then
    raise exception 'invalid Studio installation';
  end if;

  -- magpie_create_locations validates parent references and accepts at most 121 rows.
  for batch in
    select jsonb_agg(entry order by position)
    from jsonb_array_elements(location_rows) with ordinality as t(entry,position)
    group by ((position-1)/121) order by ((position-1)/121)
  loop
    perform public.magpie_create_locations(target_workspace_id, batch);
  end loop;
  update public.studio_plans
     set root_id=root_code, parent_id=location_rows->0->>'parent_code',
         installed_token=confirmation_token, updated_at=now()
   where id=target_plan_id;
  return jsonb_build_object('root_id',root_code,'created',true);
exception
  when unique_violation or foreign_key_violation then
    return jsonb_build_object('error','conflict');
end;
$$;

revoke all on function public.magpie_install_studio_plan(uuid,uuid,uuid,bigint,bigint,text,jsonb)
  from public, anon, authenticated;
grant execute on function public.magpie_install_studio_plan(uuid,uuid,uuid,bigint,bigint,text,jsonb)
  to service_role;
