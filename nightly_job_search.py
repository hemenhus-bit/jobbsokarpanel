create table if not exists public.jobs (
  id bigint generated always as identity primary key,
  external_id text unique not null,
  titel text not null,
  arbetsgivare text not null,
  ort text not null,
  lank text not null,
  sista_ansokningsdag date,
  betyg smallint check (betyg between 1 and 5),
  motivering text,
  status text not null default 'Ny',
  anteckning text default '',
  created_at timestamptz not null default now()
);

-- Index för snabb sortering i panelen
create index if not exists idx_jobs_created_at on public.jobs (created_at desc);
create index if not exists idx_jobs_betyg on public.jobs (betyg desc);

-- Aktivera Row Level Security (RLS)
alter table public.jobs enable row level security;

-- Tillåt webbpanelen (anon key) att läsa jobb samt uppdatera status & anteckning
create policy "Allow public read"
  on public.jobs for select
  using (true);

create policy "Allow public update status and notes"
  on public.jobs for update
  using (true)
  with check (true);
