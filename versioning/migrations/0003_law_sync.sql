-- Migrazione 0003: diario degli aggiornamenti quotidiani. Idempotente, dopo la 0001.

create table if not exists law_versioning.law_sync_runs (
  id bigint generated always as identity primary key,
  source text not null,
  started_at timestamptz not null,
  finished_at timestamptz not null default now(),
  window_from date,
  window_to date,
  -- ok = tutto a posto | partial = alcuni atti rimandati al giro dopo | error = archivio non toccato
  status text not null check (status in ('ok', 'partial', 'error')),
  acts_checked integer not null default 0,
  acts_added integer not null default 0,
  acts_changed integer not null default 0,
  acts_unchanged integer not null default 0,
  acts_held integer not null default 0,
  -- atti che la fonte dichiara di avere: se si allontana dal nostro totale manca qualcosa
  source_total integer,
  message text not null default ''
);

create index if not exists law_sync_runs_source_idx
  on law_versioning.law_sync_runs (source, started_at desc);

create table if not exists law_versioning.law_sync_acts (
  run_id bigint not null references law_versioning.law_sync_runs(id) on delete cascade,
  codice text not null,
  gu_date date not null,
  outcome text not null check (outcome in ('added', 'changed', 'unchanged', 'held')),
  source_modified text not null default '',
  -- dati con cui richiedere di nuovo un atto rimandato
  source_ref jsonb not null default '{}',
  detail text not null default '',
  primary key (run_id, codice, gu_date)
);

create index if not exists law_sync_acts_act_idx
  on law_versioning.law_sync_acts (codice, gu_date, run_id desc);

grant select on law_versioning.law_sync_runs, law_versioning.law_sync_acts to anon, authenticated;

do $$
declare
  t text;
begin
  foreach t in array array['law_sync_runs', 'law_sync_acts'] loop
    execute format('alter table law_versioning.%I enable row level security', t);
    if not exists (
      select 1 from pg_policies
      where schemaname = 'law_versioning' and tablename = t and policyname = t || '_public_read'
    ) then
      execute format('create policy %I on law_versioning.%I for select to anon, authenticated using (true)',
                     t || '_public_read', t);
    end if;
  end loop;
end
$$;
