-- Run against a disposable database with all migrations applied. No network services.
begin;
insert into auth.users (id) values ('00000000-0000-4000-8000-000000000001');
insert into public.workspaces (id,owner_id,name)
values ('00000000-0000-4000-8000-000000000002','00000000-0000-4000-8000-000000000001','Studio fixture');
set local role service_role;

do $test$
declare
  actor uuid := '00000000-0000-4000-8000-000000000001';
  space uuid := '00000000-0000-4000-8000-000000000002';
  plan_id uuid := '00000000-0000-4000-8000-000000000003';
  root text := 'studio-' || plan_id;
  rows jsonb;
  result jsonb;
begin
  if has_table_privilege('authenticated','public.studio_plans','select')
      or has_table_privilege('anon','public.studio_profiles','select')
      or has_function_privilege('authenticated',
        'public.magpie_install_studio_plan(uuid,uuid,uuid,bigint,bigint,text,jsonb)','execute') then
    raise exception 'private storage or installer exposed';
  end if;
  insert into public.studio_plans (id,user_id,workspace_id,name,plan,preview_key)
  values (plan_id,actor,space,'Cabinet','{}','fixture');
  insert into public.locations (workspace_id,local_code,label,type)
  values (space,'old','Old room','room');

  select jsonb_build_array(jsonb_build_object(
           'local_code',root,'type','cabinet','label','Cabinet','parent_code','old'))
         || jsonb_agg(jsonb_build_object(
           'local_code','slot-'||n,'parent_code',root,'type','bin','label','Bin '||n,
           'cell_col',n-1,'cell_row',0) order by n)
  into rows from generate_series(1,121) n;

  update public.workspace_members set role='viewer' where workspace_id=space and user_id=actor;
  result := public.magpie_install_studio_plan(space,actor,plan_id,1,0,'test',rows);
  assert result->>'error'='forbidden';
  update public.workspace_members set role='member' where workspace_id=space and user_id=actor;
  result := public.magpie_install_studio_plan(space,actor,plan_id,2,0,'test',rows);
  assert result->>'error'='stale';
  result := public.magpie_install_studio_plan(space,actor,plan_id,1,1,'test',rows);
  assert result->>'error'='stale';

  -- A duplicate local code in batch two must undo every row in batch one.
  result := public.magpie_install_studio_plan(space,actor,plan_id,1,0,'test',
    jsonb_set(rows,'{121,local_code}','"old"'));
  assert result->>'error'='conflict';
  assert (select count(*)=1 from public.locations where workspace_id=space);
  assert (select root_id is null from public.studio_plans where id=plan_id);

  result := public.magpie_install_studio_plan(space,actor,plan_id,1,0,'test',rows);
  assert result=jsonb_build_object('root_id',root,'created',true);
  result := public.magpie_install_studio_plan(space,actor,plan_id,1,0,'test',rows);
  assert result=jsonb_build_object('root_id',root,'created',false);
  assert (select count(*)=123 from public.locations where workspace_id=space);
  assert (select cell_col=120 from public.locations where workspace_id=space and local_code='slot-121');
end;
$test$;

rollback;
