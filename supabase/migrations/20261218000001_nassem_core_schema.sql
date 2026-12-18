-- NASSEM Core Simulation Results Schema for Supabase PostgreSQL
-- Follows Supabase Postgres best practices:
--   - bigint identity PKs, timestamptz, exact numeric for NGN currency
--   - Explicit indexes on all foreign key and RLS filter columns
--   - Row-Level Security (RLS) enabled on every table in `public`

create table if not exists public.nassem_runs (
    id bigint generated always as identity primary key,
    run_id text not null unique,
    workspace_id text,
    owner_id uuid references auth.users (id) on delete set null,
    scenario_name text not null default '',
    pricing_regime text not null default 'uniform'
        check (pricing_regime in ('uniform', 'zonal', 'lmp')),
    intervals_count integer not null default 0 check (intervals_count >= 0),
    total_demand_mwh numeric(16, 4) not null default 0,
    total_dispatched_mwh numeric(16, 4) not null default 0,
    total_unserved_mwh numeric(16, 4) not null default 0,
    total_invoiced_ngn numeric(20, 2) not null default 0,
    total_collected_ngn numeric(20, 2) not null default 0,
    total_remitted_ngn numeric(20, 2) not null default 0,
    total_shortfall_ngn numeric(20, 2) not null default 0,
    total_mo_fees_ngn numeric(20, 2) not null default 0,
    total_tariff_subsidy_ngn numeric(20, 2) not null default 0,
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table if not exists public.nassem_dispatches (
    id bigint generated always as identity primary key,
    run_id text not null references public.nassem_runs (run_id) on delete cascade,
    timestep timestamptz not null,
    unit_id text not null,
    tier text not null
        check (tier in ('export_priority', 'bilateral_firm', 'nbet_vesting', 'spot_pool')),
    buyer_id text,
    dispatched_mw numeric(12, 4) not null check (dispatched_mw >= 0),
    price_ngn_per_mwh numeric(14, 2) not null check (price_ngn_per_mwh >= 0)
);

create table if not exists public.nassem_disco_settlements (
    id bigint generated always as identity primary key,
    run_id text not null references public.nassem_runs (run_id) on delete cascade,
    timestep timestamptz not null,
    disco_id text not null,
    energy_delivered_mwh numeric(14, 4) not null check (energy_delivered_mwh >= 0),
    billed_revenue_ngn numeric(20, 2) not null,
    collected_revenue_ngn numeric(20, 2) not null,
    effective_atcc_loss_rate numeric(6, 5) not null
        check (effective_atcc_loss_rate >= 0 and effective_atcc_loss_rate <= 1),
    paid_bilateral_ngn numeric(20, 2) not null default 0,
    paid_nbet_ngn numeric(20, 2) not null default 0,
    paid_market_fees_ngn numeric(20, 2) not null default 0,
    paid_spot_pool_ngn numeric(20, 2) not null default 0,
    disco_retained_margin_ngn numeric(20, 2) not null default 0,
    market_shortfall_ngn numeric(20, 2) not null default 0,
    tariff_subsidy_ngn numeric(20, 2) not null default 0
);

create table if not exists public.nassem_genco_settlements (
    id bigint generated always as identity primary key,
    run_id text not null references public.nassem_runs (run_id) on delete cascade,
    timestep timestamptz not null,
    unit_id text not null,
    energy_sold_mwh numeric(14, 4) not null check (energy_sold_mwh >= 0),
    invoiced_ngn numeric(20, 2) not null,
    realized_cash_ngn numeric(20, 2) not null,
    remittance_ratio numeric(6, 5) not null
        check (remittance_ratio >= 0 and remittance_ratio <= 1)
);

-- Foreign key & query indexes
create index if not exists nassem_runs_owner_id_idx
    on public.nassem_runs (owner_id);
create index if not exists nassem_runs_workspace_id_idx
    on public.nassem_runs (workspace_id);
create index if not exists nassem_dispatches_run_timestep_idx
    on public.nassem_dispatches (run_id, timestep);
create index if not exists nassem_disco_settlements_run_timestep_idx
    on public.nassem_disco_settlements (run_id, timestep);
create index if not exists nassem_genco_settlements_run_timestep_idx
    on public.nassem_genco_settlements (run_id, timestep);

-- Enable Row-Level Security on all exposed tables
alter table public.nassem_runs enable row level security;
alter table public.nassem_dispatches enable row level security;
alter table public.nassem_disco_settlements enable row level security;
alter table public.nassem_genco_settlements enable row level security;

-- Owner-scoped RLS policies for authenticated ML4PS portal users
-- (Server-side batch ETL / FastAPI workers using service_role bypass RLS safely)
create policy "nassem_runs_select_own"
    on public.nassem_runs for select
    to authenticated
    using ((select auth.uid()) = owner_id);

create policy "nassem_runs_insert_own"
    on public.nassem_runs for insert
    to authenticated
    with check ((select auth.uid()) = owner_id);

create policy "nassem_runs_update_own"
    on public.nassem_runs for update
    to authenticated
    using ((select auth.uid()) = owner_id)
    with check ((select auth.uid()) = owner_id);

create policy "nassem_runs_delete_own"
    on public.nassem_runs for delete
    to authenticated
    using ((select auth.uid()) = owner_id);

create policy "nassem_dispatches_select_own"
    on public.nassem_dispatches for select
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_dispatches.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_dispatches_insert_own"
    on public.nassem_dispatches for insert
    to authenticated
    with check (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_dispatches.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_dispatches_delete_own"
    on public.nassem_dispatches for delete
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_dispatches.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_disco_settlements_select_own"
    on public.nassem_disco_settlements for select
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_disco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_disco_settlements_insert_own"
    on public.nassem_disco_settlements for insert
    to authenticated
    with check (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_disco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_disco_settlements_delete_own"
    on public.nassem_disco_settlements for delete
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_disco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_genco_settlements_select_own"
    on public.nassem_genco_settlements for select
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_genco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_genco_settlements_insert_own"
    on public.nassem_genco_settlements for insert
    to authenticated
    with check (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_genco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );

create policy "nassem_genco_settlements_delete_own"
    on public.nassem_genco_settlements for delete
    to authenticated
    using (
        exists (
            select 1 from public.nassem_runs r
            where r.run_id = nassem_genco_settlements.run_id
              and r.owner_id = (select auth.uid())
        )
    );
