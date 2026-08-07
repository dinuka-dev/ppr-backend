begin;

create table public.property_first_runs (
    id bigint generated always as identity primary key,
    property_id uuid not null
        references public.properties(id) on delete cascade,
    name text,
    status text not null default 'pending',
    progress_done integer not null default 0,
    progress_total integer not null,
    error text,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    constraint property_first_runs_status_check
        check (status in ('pending', 'running', 'completed', 'failed')),
    constraint property_first_runs_progress_done_check
        check (progress_done >= 0),
    constraint property_first_runs_progress_total_check
        check (progress_total > 0),
    constraint property_first_runs_progress_bounds_check
        check (progress_done <= progress_total),
    constraint property_first_runs_id_property_unique
        unique (id, property_id)
);

create table public.property_first_results (
    id bigint generated always as identity primary key,
    run_id bigint not null,
    property_id uuid not null,
    requirement_id uuid not null
        references public.requirements(id) on delete restrict,
    matching_configuration_snapshot jsonb not null,
    result_status text not null default 'pending',
    hard_gate_passed boolean,
    hard_gate_rejected_by text[] not null default '{}'::text[],
    hard_gates jsonb not null default '[]'::jsonb,
    overall_score double precision,
    locality_fit_score public.match_score,
    locality_fit_score_confidence public.match_confidence,
    micro_location_fit_score public.match_score,
    micro_location_fit_score_confidence public.match_confidence,
    transport_proximity_fit_score public.match_score,
    transport_proximity_fit_score_confidence public.match_confidence,
    demand_signal_fit_score public.match_score,
    demand_signal_fit_score_confidence public.match_confidence,
    property_size_fit_score public.match_score,
    property_size_fit_score_confidence public.match_confidence,
    outside_space_fit_score public.match_score,
    outside_space_fit_score_confidence public.match_confidence,
    site_footprint_fit_score public.match_score,
    site_footprint_fit_score_confidence public.match_confidence,
    parking_space_fit_score public.match_score,
    parking_space_fit_score_confidence public.match_confidence,
    building_type_fit_score public.match_score,
    building_type_fit_score_confidence public.match_confidence,
    use_class_fit_score public.match_score,
    use_class_fit_score_confidence public.match_confidence,
    planning_restriction_fit_score public.match_score,
    planning_restriction_fit_score_confidence public.match_confidence,
    current_use_fit_score public.match_score,
    current_use_fit_score_confidence public.match_confidence,
    occupational_status_fit_score public.match_score,
    occupational_status_fit_score_confidence public.match_confidence,
    conversion_complexity_fit_score public.match_score,
    conversion_complexity_fit_score_confidence public.match_confidence,
    detailed_scores jsonb not null default '{}'::jsonb,
    failed_mandatory_criteria text[] not null default '{}'::text[],
    error text,
    evaluated_property_updated_at timestamp with time zone,
    evaluated_requirement_updated_at timestamp with time zone,
    created_at timestamp with time zone not null default now(),
    updated_at timestamp with time zone not null default now(),
    constraint property_first_results_run_property_fkey
        foreign key (run_id, property_id)
        references public.property_first_runs(id, property_id)
        on delete cascade,
    constraint property_first_results_run_requirement_unique
        unique (run_id, requirement_id),
    constraint property_first_results_status_check
        check (
            result_status in (
                'pending',
                'qualified',
                'hard_gate_rejected',
                'mandatory_criteria_rejected',
                'ai_scoring_failed'
            )
        ),
    constraint property_first_results_overall_score_check
        check (
            overall_score is null
            or (overall_score >= 0 and overall_score <= 100)
        )
);

create index idx_property_first_runs_property_id
    on public.property_first_runs(property_id);
create index idx_property_first_runs_status_created_at
    on public.property_first_runs(status, created_at, id);
create index idx_property_first_results_run_status
    on public.property_first_results(run_id, result_status);
create index idx_property_first_results_requirement_id
    on public.property_first_results(requirement_id);

create view public.qualified_property_first_results as
select *
from public.property_first_results
where result_status = 'qualified';

create function public.keep_property_first_result_workload_frozen()
returns trigger
language plpgsql
as $$
begin
    if new.run_id is distinct from old.run_id
        or new.property_id is distinct from old.property_id
        or new.requirement_id is distinct from old.requirement_id
        or new.matching_configuration_snapshot is distinct from old.matching_configuration_snapshot
    then
        raise exception
            'A property-first result workload and configuration snapshot cannot be changed';
    end if;

    return new;
end;
$$;

create trigger trg_property_first_runs_updated_at
before update on public.property_first_runs
for each row execute function public.set_updated_at();

create trigger trg_property_first_results_updated_at
before update on public.property_first_results
for each row execute function public.set_updated_at();

create trigger trg_property_first_results_keep_workload_frozen
before update on public.property_first_results
for each row execute function public.keep_property_first_result_workload_frozen();

commit;
