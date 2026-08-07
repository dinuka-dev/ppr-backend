begin;

alter table public.property_first_runs
add column name text;

commit;
