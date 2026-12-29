-- Leggi regionali: atti, versioni, testo per articolo, cambiamenti, collegamenti e note.
-- Schema separato da law_versioning: si carica, si aggiorna e si toglie senza toccare gli atti dello Stato.
create schema if not exists law_regional;

-- Una riga per Regione, con la fonte da citare e le condizioni lette sul sito
create table if not exists law_regional.sources (
  region text primary key,
  name text not null,
  url text not null,
  license text,
  terms text not null,
  downloaded_on date not null
);

create table if not exists law_regional.acts (
  urn text primary key,
  region text not null references law_regional.sources(region),
  act_type text not null,
  act_date date,
  number text,
  title text,
  published_on date,
  repealed boolean not null default false,
  has_text boolean not null default true
);

create table if not exists law_regional.versions (
  urn text not null references law_regional.acts(urn) on delete cascade,
  n integer not null check (n >= 0),
  valid_from date,                              -- null: la data non si ricava dalla fonte
  date_certain boolean not null,                -- false: data stimata, non scritta dalla fonte
  article_count integer not null check (article_count >= 0),
  version_type text not null,
  site_note text,
  primary key (urn, n)
);

-- La versione 0 contiene tutti gli articoli, le altre solo quelli cambiati (body null = articolo tolto).
-- Prima e dopo di una modifica si leggono da qui, senza salvare i testi due volte.
create table if not exists law_regional.texts (
  urn text not null,
  n integer not null,
  article text not null,
  position integer not null,
  change_type text not null check (change_type in ('initial', 'added', 'modified', 'removed')),
  body text,
  primary key (urn, article, n),
  foreign key (urn, n) references law_regional.versions(urn, n) on delete cascade,
  check ((change_type = 'removed') = (body is null))
);

create index if not exists texts_version_idx on law_regional.texts (urn, n, position);

-- source_urn ha modificato target_urn. Le due leggi possono mancare dall'archivio, quindi niente chiave esterna.
create table if not exists law_regional.links (
  id bigint primary key,
  region text not null references law_regional.sources(region),
  source_urn text not null,
  target_urn text not null,
  event_date date,
  action text,
  version_n integer,
  origin text not null check (origin in ('version', 'note', 'modifying_act_note', 'modifying_act_text')),
  doubtful boolean not null default false        -- la fonte indica una legge piu vecchia di quella modificata
);

create index if not exists links_target_idx on law_regional.links (target_urn, event_date desc);
create index if not exists links_source_idx on law_regional.links (source_urn);

create table if not exists law_regional.notes (
  id bigint primary key,
  urn text not null references law_regional.acts(urn) on delete cascade,
  article text,
  action text,
  source_urn text,
  effective_date date,
  previous_text text,
  note text not null
);

create index if not exists notes_urn_idx on law_regional.notes (urn, article);

create extension if not exists pg_trgm;
create index if not exists acts_region_idx on law_regional.acts (region, act_date desc);
create index if not exists acts_title_trgm_idx on law_regional.acts using gin (title gin_trgm_ops);

-- Testo di un atto com'era alla versione indicata
create or replace function law_regional.text_at(p_urn text, p_n integer)
returns table (article text, "position" integer, body text)
language sql stable security invoker set search_path = ''
as $$
  select q.article, q.position, q.body
  from (
    select distinct on (t.article) t.article, t.position, t.body
    from law_regional.texts t
    where t.urn = p_urn and t.n <= p_n
    order by t.article, t.n desc
  ) q
  where q.body is not null
  order by q.position
$$;

grant usage on schema law_regional to anon, authenticated;
grant select on all tables in schema law_regional to anon, authenticated;

do $$
declare
  t text;
begin
  foreach t in array array['sources', 'acts', 'versions', 'texts', 'links', 'notes'] loop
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
