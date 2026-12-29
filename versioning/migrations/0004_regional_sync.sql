-- Migrazione 0004: diario degli aggiornamenti delle leggi regionali. Idempotente, dopo la 0002.

create table if not exists law_regional.sync_runs (
  id bigint generated always as identity primary key,
  region text not null references law_regional.sources(region),
  started_at timestamptz not null,
  finished_at timestamptz not null default now(),
  -- ok = tutto a posto | partial = alcune leggi rimandate al giro dopo | error = archivio non toccato
  status text not null check (status in ('ok', 'partial', 'error')),
  acts_checked integer not null default 0,
  acts_added integer not null default 0,
  acts_changed integer not null default 0,
  acts_unchanged integer not null default 0,
  acts_held integer not null default 0,
  message text not null default ''
);

create index if not exists sync_runs_region_idx on law_regional.sync_runs (region, started_at desc);

create table if not exists law_regional.sync_acts (
  run_id bigint not null references law_regional.sync_runs(id) on delete cascade,
  urn text not null,
  outcome text not null check (outcome in ('added', 'changed', 'unchanged', 'held')),
  reason text not null default '',              -- perche e stata ricontrollata
  detail text not null default '',
  primary key (run_id, urn)
);

create index if not exists sync_acts_urn_idx on law_regional.sync_acts (urn, run_id desc);

grant select on law_regional.sync_runs, law_regional.sync_acts to anon, authenticated;

do $$
declare
  t text;
begin
  foreach t in array array['sync_runs', 'sync_acts'] loop
    execute format('alter table law_regional.%I enable row level security', t);
    if not exists (
      select 1 from pg_policies where schemaname = 'law_regional' and tablename = t and policyname = t || '_public_read'
    ) then
      execute format('create policy %I on law_regional.%I for select to anon, authenticated using (true)',
                     t || '_public_read', t);
    end if;
  end loop;
end
$$;
