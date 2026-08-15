# Database Table Schemas

Current live schema.

Public tables found:
- `matching_scores`
- `matching_tasks`
- `property_first_results`
- `property_first_runs`
- `properties`
- `property_ingestion_runs`
- `property_ingestion_run_properties`
- `requirements`

Public views found:
- `qualified_property_first_results`
- `qualified_matching_scores`

Custom domain types used in `public.matching_scores` and
`public.property_first_results`:
- `match_score`: `double precision` constrained to values from `0` to `10`
- `match_confidence`: `double precision` constrained to values from `0` to `1`

## `public.properties`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `uuid` | No | `gen_random_uuid()` |
| 2 | `source` | `text` | No | - |
| 3 | `listing_id` | `text` | No | - |
| 4 | `transaction_type` | `text` | Yes | - |
| 5 | `tenure` | `text` | Yes | - |
| 6 | `full_address` | `text` | Yes | - |
| 7 | `postal_code` | `text` | Yes | - |
| 8 | `sector` | `text` | Yes | - |
| 9 | `sub_sector` | `text` | Yes | - |
| 10 | `price` | `numeric` | Yes | - |
| 11 | `property_size_sqft` | `numeric` | Yes | - |
| 12 | `parking` | `text` | Yes | - |
| 13 | `latitude` | `double precision` | Yes | - |
| 14 | `longitude` | `double precision` | Yes | - |
| 15 | `status` | `text` | Yes | - |
| 16 | `website_url` | `text` | Yes | - |
| 17 | `raw_data` | `jsonb` | No | - |
| 18 | `normalized_data` | `jsonb` | Yes | - |
| 19 | `quality_flags` | `text[]` | Yes | `'{}'::text[]` |
| 20 | `created_at` | `timestamp with time zone` | No | `now()` |
| 21 | `updated_at` | `timestamp with time zone` | No | `now()` |
| 22 | `normalized` | `boolean` | No | `false` |
| 23 | `first_seen_at` | `timestamp with time zone` | No | - |
| 24 | `last_seen_at` | `timestamp with time zone` | No | - |

Keys and relationships:
- Primary key: `id`
- Unique: `properties_source_listing_key` on (`source`, `listing_id`)
- Checks: `source` and `listing_id` must both be non-blank
- A property is a stable current listing and is not owned by an ingestion run

Indexes:
- `idx_properties_normalized_data` using `GIN` on `normalized_data`
- `idx_properties_postal_code` on `postal_code`
- `idx_properties_price` on `price`
- `idx_properties_quality_flags` using `GIN` on `quality_flags`
- `idx_properties_raw_data` using `GIN` on `raw_data`
- `idx_properties_sector` on `sector`
- `idx_properties_size` on `property_size_sqft`
- `properties_source_listing_key` on `source, listing_id`
- `idx_properties_status` on `status`
- `idx_properties_sub_sector` on `sub_sector`

Triggers:
- `trg_properties_updated_at`: `BEFORE UPDATE`, keeps `updated_at` current

## `public.property_ingestion_runs`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `bigint` | No | `GENERATED ALWAYS AS IDENTITY` |
| 2 | `batch_reference` | `text` | No | - |
| 3 | `source` | `text` | No | - |
| 4 | `received_count` | `integer` | No | `0` |
| 5 | `inserted_count` | `integer` | No | `0` |
| 6 | `updated_count` | `integer` | No | `0` |
| 7 | `unchanged_count` | `integer` | No | `0` |
| 8 | `rejected_count` | `integer` | No | `0` |
| 9 | `created_at` | `timestamp with time zone` | No | `now()` |
| 10 | `updated_at` | `timestamp with time zone` | No | `now()` |

Keys and relationships:
- Primary key: `id`
- Unique: `property_ingestion_runs_batch_reference_key` on `batch_reference`
- Checks: `batch_reference` and `source` must be non-blank
- Checks: all counts are non-negative and `received_count` equals the sum of
  inserted, updated, unchanged, and rejected counts
- A run records one accepted submission; it does not own property rows

Indexes:
- `idx_property_ingestion_runs_created_at` on `created_at DESC`
- `property_ingestion_runs_batch_reference_key` on `batch_reference`

Triggers:
- `trg_property_ingestion_runs_set_updated_at`: `BEFORE UPDATE`, keeps
  `updated_at` current

## `public.property_ingestion_run_properties`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `ingestion_run_id` | `bigint` | No | - |
| 2 | `property_id` | `uuid` | No | - |
| 3 | `outcome` | `text` | No | - |
| 4 | `observed_at` | `timestamp with time zone` | No | - |

Keys and relationships:
- Primary key: (`ingestion_run_id`, `property_id`)
- Foreign key: `ingestion_run_id -> property_ingestion_runs(id)` on delete
  `CASCADE`
- Foreign key: `property_id -> properties(id)` on delete `CASCADE`
- `outcome` must be `inserted`, `updated`, or `unchanged`
- The relationship records how a run observed a stable property; it contains
  no property payload or history

Indexes:
- `property_ingestion_run_properties_pkey` on `ingestion_run_id, property_id`
- `idx_property_ingestion_run_properties_property_id` on `property_id`

## `public.requirements`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `uuid` | No | `gen_random_uuid()` |
| 2 | `operator` | `text` | Yes | - |
| 3 | `sector` | `text` | Yes | - |
| 4 | `sub_sector` | `text` | Yes | - |
| 5 | `location_raw_text` | `text` | Yes | - |
| 6 | `min_size_sqft` | `numeric` | Yes | - |
| 7 | `max_size_sqft` | `numeric` | Yes | - |
| 8 | `target_size_sqft` | `numeric` | Yes | - |
| 9 | `outdoor_space_required` | `boolean` | Yes | - |
| 10 | `target_outdoor_space_sqft` | `numeric` | Yes | - |
| 11 | `parking_required` | `boolean` | Yes | - |
| 12 | `target_parking_spaces` | `integer` | Yes | - |
| 13 | `freehold_leasehold` | `text` | Yes | - |
| 14 | `building_type` | `text` | Yes | - |
| 15 | `servicing` | `text` | Yes | - |
| 16 | `accepted_use_classes` | `text[]` | Yes | - |
| 17 | `excluded_use_classes` | `text[]` | Yes | - |
| 18 | `raw_data` | `jsonb` | No | - |
| 19 | `normalized_location` | `jsonb` | No | - |
| 20 | `normalized_size_and_use` | `jsonb` | No | - |
| 21 | `created_at` | `timestamp with time zone` | No | `now()` |
| 22 | `updated_at` | `timestamp with time zone` | No | `now()` |
| 23 | `normalized` | `boolean` | No | `false` |
| 24 | `suggested_matching_configuration` | `jsonb` | Yes | - |

`suggested_matching_configuration` stores the complete fourteen-criterion
configuration proposed while normalizing a requirement. It remains `NULL` for
newly imported requirements until configuration generation succeeds. The
suggestion is immutable matching advice: it retains AI/system reasons and
source metadata, and approving or adjusting a task never rewrites it.

Keys and relationships:
- Primary key: `id`

Indexes:
- `idx_requirements_normalized_location` using `GIN` on `normalized_location`
- `idx_requirements_normalized_size_and_use` using `GIN` on `normalized_size_and_use`
- `idx_requirements_operator` on `operator`
- `idx_requirements_raw_data` using `GIN` on `raw_data`
- `idx_requirements_sector` on `sector`
- `idx_requirements_size_range` on `min_size_sqft, max_size_sqft`
- `idx_requirements_sub_sector` on `sub_sector`
- `idx_requirements_use_classes` using `GIN` on `accepted_use_classes`

Triggers:
- `trg_requirements_updated_at`: `BEFORE UPDATE`, keeps `updated_at` current

## `public.matching_tasks`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `bigint` | No | `GENERATED ALWAYS AS IDENTITY` |
| 2 | `source_task_id` | `integer` | Yes | - |
| 3 | `created_at` | `timestamp with time zone` | No | `now()` |
| 4 | `updated_at` | `timestamp with time zone` | No | `now()` |
| 5 | `name` | `text` | No | - |
| 6 | `requirement_id` | `uuid` | No | - |
| 7 | `property_ids` | `uuid[]` | No | `'{}'::uuid[]` |
| 8 | `approved_matching_configuration` | `jsonb` | No | - |
| 9 | `status` | `text` | No | `'pending'::text` |
| 10 | `progress_done` | `integer` | No | `0` |
| 11 | `progress_total` | `integer` | No | `0` |
| 12 | `notes` | `text` | Yes | - |
| 13 | `error` | `text` | Yes | - |
| 14 | `task_type` | `text` | No | `'normal'::text` |

Live table note:
- PostgreSQL `ALTER TABLE ... ADD COLUMN` appends new columns physically, so `source_task_id` is logically documented after `id` here but currently sits at the end of the live table's physical column order.

Keys and relationships:
- Primary key: `id`
- Foreign key: `requirement_id -> requirements(id)` on delete `RESTRICT`
- `source_task_id` links a `configuration_adjusted` task to the completed task
  whose stored property scores it reuses. Source existence and completed status
  are enforced by the task-creation application boundary.

Checks:
- `status` must be one of `pending`, `running`, `completed`, `failed`, or `cancelled`
- `progress_done >= 0`
- `progress_total >= 0`
- `progress_done <= progress_total` when `progress_total != 0`
- `task_type` must be one of `normal` or `configuration_adjusted`

Approved matching configuration:
- A versioned task-owned JSON snapshot containing exactly the fourteen canonical criteria.
- Version 1 entries store only `criterion`, `weight`, `mandatory`, and `mandatory_threshold`.
- The snapshot is separate from the linked requirement's immutable suggestion:
  it stores the analyst's effective decisions but does not duplicate AI reasons
  or source metadata.
- This snapshot is the sole task-level source for qualification and ranking.
  Mandatory criteria and their thresholds decide suitability; weights decide
  ranking.
- `normal` tasks score properties and apply the snapshot.
  `configuration_adjusted` tasks reuse scores from `source_task_id`, then
  requalify and rerank without calling the scoring AI.
- The former `weights` column was removed without backfill while the table was empty.

Indexes:
- `idx_matching_tasks_created_at` on `created_at DESC`
- `idx_matching_tasks_property_ids_gin` using `GIN` on `property_ids`
- `idx_matching_tasks_requirement_id` on `requirement_id`
- `idx_matching_tasks_status` on `status`

Triggers:
- `trg_matching_tasks_set_default_name`: `BEFORE INSERT` and `BEFORE UPDATE`, derives a default task name from `requirement_id`, `property_ids`, and `name`
- `trg_matching_tasks_set_updated_at`: `BEFORE UPDATE`, keeps `updated_at` current

## `public.matching_scores`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `bigint` | No | `GENERATED ALWAYS AS IDENTITY` |
| 2 | `created_at` | `timestamp with time zone` | No | `now()` |
| 3 | `updated_at` | `timestamp with time zone` | No | `now()` |
| 4 | `task_id` | `bigint` | No | - |
| 5 | `property_id` | `uuid` | No | - |
| 6 | `requirement_id` | `uuid` | No | - |
| 7 | `listing_id` | `text` | Yes | - |
| 8 | `full_address` | `text` | Yes | - |
| 9 | `website_url` | `text` | Yes | - |
| 10 | `hard_gate_passed` | `boolean` | No | `false` |
| 11 | `hard_gate_rejected_by` | `text[]` | No | `'{}'::text[]` |
| 12 | `hard_gates` | `jsonb` | No | `'[]'::jsonb` |
| 13 | `locality_fit_score` | `match_score` | No | `0` |
| 14 | `locality_fit_score_confidence` | `match_confidence` | No | `0` |
| 15 | `micro_location_fit_score` | `match_score` | No | `0` |
| 16 | `micro_location_fit_score_confidence` | `match_confidence` | No | `0` |
| 17 | `transport_proximity_fit_score` | `match_score` | No | `0` |
| 18 | `transport_proximity_fit_score_confidence` | `match_confidence` | No | `0` |
| 19 | `demand_signal_fit_score` | `match_score` | No | `0` |
| 20 | `demand_signal_fit_score_confidence` | `match_confidence` | No | `0` |
| 21 | `property_size_fit_score` | `match_score` | No | `0` |
| 22 | `property_size_fit_score_confidence` | `match_confidence` | No | `0` |
| 23 | `outside_space_fit_score` | `match_score` | No | `0` |
| 24 | `outside_space_fit_score_confidence` | `match_confidence` | No | `0` |
| 25 | `site_footprint_fit_score` | `match_score` | No | `0` |
| 26 | `site_footprint_fit_score_confidence` | `match_confidence` | No | `0` |
| 27 | `parking_space_fit_score` | `match_score` | No | `0` |
| 28 | `parking_space_fit_score_confidence` | `match_confidence` | No | `0` |
| 29 | `building_type_fit_score` | `match_score` | No | `0` |
| 30 | `building_type_fit_score_confidence` | `match_confidence` | No | `0` |
| 31 | `use_class_fit_score` | `match_score` | No | `0` |
| 32 | `use_class_fit_score_confidence` | `match_confidence` | No | `0` |
| 33 | `planning_restriction_fit_score` | `match_score` | No | `0` |
| 34 | `planning_restriction_fit_score_confidence` | `match_confidence` | No | `0` |
| 35 | `current_use_fit_score` | `match_score` | No | `0` |
| 36 | `current_use_fit_score_confidence` | `match_confidence` | No | `0` |
| 37 | `occupational_status_fit_score` | `match_score` | No | `0` |
| 38 | `occupational_status_fit_score_confidence` | `match_confidence` | No | `0` |
| 39 | `conversion_complexity_fit_score` | `match_score` | No | `0` |
| 40 | `conversion_complexity_fit_score_confidence` | `match_confidence` | No | `0` |
| 41 | `detailed_scores` | `jsonb` | No | `'{}'::jsonb` |
| 42 | `success` | `boolean` | No | `false` |
| 43 | `score` | `double precision` | No | `0` |
| 44 | `result_status` | `text` | No | `'qualified'::text` |

Keys and relationships:
- Primary key: `id`
- Unique: `matching_scores_task_property_unique` on `(`task_id`, `property_id`)`
- Foreign key: `task_id -> matching_tasks(id)` on delete `CASCADE`
- Foreign key: `property_id -> properties(id)` on delete `CASCADE`
- Foreign key: `requirement_id -> requirements(id)` on delete `CASCADE`

Checks:
- `result_status` must be one of `qualified`, `hard_gate_rejected`, `mandatory_criteria_rejected`, or `ai_scoring_failed`

Indexes:
- `idx_matching_scores_building_type_fit_score` on `building_type_fit_score`
- `idx_matching_scores_conversion_complexity_fit_score` on `conversion_complexity_fit_score`
- `idx_matching_scores_created_at` on `created_at DESC`
- `idx_matching_scores_current_use_fit_score` on `current_use_fit_score`
- `idx_matching_scores_demand_signal_fit_score` on `demand_signal_fit_score`
- `idx_matching_scores_locality_fit_score` on `locality_fit_score`
- `idx_matching_scores_micro_location_fit_score` on `micro_location_fit_score`
- `idx_matching_scores_occupational_status_fit_score` on `occupational_status_fit_score`
- `idx_matching_scores_outside_space_fit_score` on `outside_space_fit_score`
- `idx_matching_scores_parking_space_fit_score` on `parking_space_fit_score`
- `idx_matching_scores_planning_restriction_fit_score` on `planning_restriction_fit_score`
- `idx_matching_scores_property_id` on `property_id`
- `idx_matching_scores_property_size_fit_score` on `property_size_fit_score`
- `idx_matching_scores_requirement_id` on `requirement_id`
- `idx_matching_scores_score` on `score`
- `idx_matching_scores_site_footprint_fit_score` on `site_footprint_fit_score`
- `idx_matching_scores_task_gate_passed` on `task_id, hard_gate_passed`
- `idx_matching_scores_task_id` on `task_id`
- `idx_matching_scores_task_result_status` on `task_id, result_status`
- `idx_matching_scores_task_id_building_type_fit_score_desc` on `task_id, building_type_fit_score DESC`
- `idx_matching_scores_task_id_conversion_complexity_fit_score_des` on `task_id, conversion_complexity_fit_score DESC`
- `idx_matching_scores_task_id_current_use_fit_score_desc` on `task_id, current_use_fit_score DESC`
- `idx_matching_scores_task_id_demand_signal_fit_score_desc` on `task_id, demand_signal_fit_score DESC`
- `idx_matching_scores_task_id_locality_fit_score_desc` on `task_id, locality_fit_score DESC`
- `idx_matching_scores_task_id_micro_location_fit_score_desc` on `task_id, micro_location_fit_score DESC`
- `idx_matching_scores_task_id_occupational_status_fit_score_desc` on `task_id, occupational_status_fit_score DESC`
- `idx_matching_scores_task_id_outside_space_fit_score_desc` on `task_id, outside_space_fit_score DESC`
- `idx_matching_scores_task_id_parking_space_fit_score_desc` on `task_id, parking_space_fit_score DESC`
- `idx_matching_scores_task_id_planning_restriction_fit_score_desc` on `task_id, planning_restriction_fit_score DESC`
- `idx_matching_scores_task_id_property_size_fit_score_desc` on `task_id, property_size_fit_score DESC`
- `idx_matching_scores_task_id_score_desc` on `task_id, score DESC`
- `idx_matching_scores_task_id_site_footprint_fit_score_desc` on `task_id, site_footprint_fit_score DESC`
- `idx_matching_scores_task_id_transport_proximity_fit_score_desc` on `task_id, transport_proximity_fit_score DESC`
- `idx_matching_scores_task_id_use_class_fit_score_desc` on `task_id, use_class_fit_score DESC`
- `idx_matching_scores_transport_proximity_fit_score` on `transport_proximity_fit_score`
- `idx_matching_scores_use_class_fit_score` on `use_class_fit_score`

Qualified-only read boundary:
- `public.qualified_matching_scores` exposes rows from `public.matching_scores` where `result_status = 'qualified'`
- Normal Matching Task Review counts, rows, selected-property review, completed overview, and CSV export read from this view
- Worker, audit, configuration-adjustment, deletion, and integrity queries continue to use the base table when they require every persisted outcome

Triggers:
- `trg_matching_scores_set_updated_at`: `BEFORE UPDATE`, keeps `updated_at` current

## `public.property_first_runs`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `bigint` | No | `GENERATED ALWAYS AS IDENTITY` |
| 2 | `property_id` | `uuid` | No | - |
| 3 | `name` | `text` | Yes | - |
| 4 | `status` | `text` | No | `'pending'::text` |
| 5 | `progress_done` | `integer` | No | `0` |
| 6 | `progress_total` | `integer` | No | - |
| 7 | `error` | `text` | Yes | - |
| 8 | `created_at` | `timestamp with time zone` | No | `now()` |
| 9 | `updated_at` | `timestamp with time zone` | No | `now()` |

Keys and relationships:
- Primary key: `id`
- Unique: `property_first_runs_id_property_unique` on `(id, property_id)`,
  used by results to enforce that their property is the run's property
- Foreign key: `property_id -> properties(id)` on delete `CASCADE`
- There is intentionally no uniqueness constraint on `property_id`; one
  property may have multiple property-first runs
- `name` is optional human-readable metadata; existing unnamed runs remain
  valid and the numeric `id` remains the run identity

Checks:
- `status` must be one of `pending`, `running`, `completed`, or `failed`
- `progress_done >= 0`
- `progress_total > 0`
- `progress_done <= progress_total`

Indexes:
- `idx_property_first_runs_property_id` on `property_id`
- `idx_property_first_runs_status_created_at` on `status, created_at, id`

Triggers:
- `trg_property_first_runs_updated_at`: `BEFORE UPDATE`, keeps `updated_at`
  current

## `public.property_first_results`

| # | Column | Type | Nullable | Default |
| --- | --- | --- | --- | --- |
| 1 | `id` | `bigint` | No | `GENERATED ALWAYS AS IDENTITY` |
| 2 | `run_id` | `bigint` | No | - |
| 3 | `property_id` | `uuid` | No | - |
| 4 | `requirement_id` | `uuid` | No | - |
| 5 | `matching_configuration_snapshot` | `jsonb` | No | - |
| 6 | `result_status` | `text` | No | `'pending'::text` |
| 7 | `hard_gate_passed` | `boolean` | Yes | - |
| 8 | `hard_gate_rejected_by` | `text[]` | No | `'{}'::text[]` |
| 9 | `hard_gates` | `jsonb` | No | `'[]'::jsonb` |
| 10 | `overall_score` | `double precision` | Yes | - |
| 11 | `locality_fit_score` | `match_score` | Yes | - |
| 12 | `locality_fit_score_confidence` | `match_confidence` | Yes | - |
| 13 | `micro_location_fit_score` | `match_score` | Yes | - |
| 14 | `micro_location_fit_score_confidence` | `match_confidence` | Yes | - |
| 15 | `transport_proximity_fit_score` | `match_score` | Yes | - |
| 16 | `transport_proximity_fit_score_confidence` | `match_confidence` | Yes | - |
| 17 | `demand_signal_fit_score` | `match_score` | Yes | - |
| 18 | `demand_signal_fit_score_confidence` | `match_confidence` | Yes | - |
| 19 | `property_size_fit_score` | `match_score` | Yes | - |
| 20 | `property_size_fit_score_confidence` | `match_confidence` | Yes | - |
| 21 | `outside_space_fit_score` | `match_score` | Yes | - |
| 22 | `outside_space_fit_score_confidence` | `match_confidence` | Yes | - |
| 23 | `site_footprint_fit_score` | `match_score` | Yes | - |
| 24 | `site_footprint_fit_score_confidence` | `match_confidence` | Yes | - |
| 25 | `parking_space_fit_score` | `match_score` | Yes | - |
| 26 | `parking_space_fit_score_confidence` | `match_confidence` | Yes | - |
| 27 | `building_type_fit_score` | `match_score` | Yes | - |
| 28 | `building_type_fit_score_confidence` | `match_confidence` | Yes | - |
| 29 | `use_class_fit_score` | `match_score` | Yes | - |
| 30 | `use_class_fit_score_confidence` | `match_confidence` | Yes | - |
| 31 | `planning_restriction_fit_score` | `match_score` | Yes | - |
| 32 | `planning_restriction_fit_score_confidence` | `match_confidence` | Yes | - |
| 33 | `current_use_fit_score` | `match_score` | Yes | - |
| 34 | `current_use_fit_score_confidence` | `match_confidence` | Yes | - |
| 35 | `occupational_status_fit_score` | `match_score` | Yes | - |
| 36 | `occupational_status_fit_score_confidence` | `match_confidence` | Yes | - |
| 37 | `conversion_complexity_fit_score` | `match_score` | Yes | - |
| 38 | `conversion_complexity_fit_score_confidence` | `match_confidence` | Yes | - |
| 39 | `detailed_scores` | `jsonb` | No | `'{}'::jsonb` |
| 40 | `failed_mandatory_criteria` | `text[]` | No | `'{}'::text[]` |
| 41 | `error` | `text` | Yes | - |
| 42 | `evaluated_property_updated_at` | `timestamp with time zone` | Yes | - |
| 43 | `evaluated_requirement_updated_at` | `timestamp with time zone` | Yes | - |
| 44 | `created_at` | `timestamp with time zone` | No | `now()` |
| 45 | `updated_at` | `timestamp with time zone` | No | `now()` |

Keys and relationships:
- Primary key: `id`
- Unique: `property_first_results_run_requirement_unique` on
  `(run_id, requirement_id)`
- Composite foreign key: `(run_id, property_id) -> property_first_runs(id,
  property_id)` on delete `CASCADE`
- Foreign key: `requirement_id -> requirements(id)` on delete `RESTRICT`

Checks:
- `result_status` must be one of `pending`, `qualified`,
  `hard_gate_rejected`, `mandatory_criteria_rejected`, or
  `ai_scoring_failed`
- `overall_score` is nullable and, when present, must be from `0` through `100`
- Every criterion score uses the `match_score` domain (`0` through `10`)
- Every confidence uses the `match_confidence` domain (`0` through `1`)

Frozen workload:
- One pending row is created for every eligible requirement in the run's
  initial transaction
- `matching_configuration_snapshot` stores the validated equal-weight
  property-first configuration, independently from later requirement changes
- `trg_property_first_results_keep_workload_frozen` prevents updates to the
  run, property, requirement, or configuration snapshot on an existing result

Indexes:
- `idx_property_first_results_run_status` on `run_id, result_status`
- `idx_property_first_results_requirement_id` on `requirement_id`

Qualified-only read boundary:
- `public.qualified_property_first_results` exposes rows from
  `public.property_first_results` where `result_status = 'qualified'`
- Worker and audit operations continue to use the base result table

Triggers:
- `trg_property_first_results_updated_at`: `BEFORE UPDATE`, keeps `updated_at`
  current
- `trg_property_first_results_keep_workload_frozen`: `BEFORE UPDATE`, keeps
  each result's workload identity and configuration snapshot immutable
