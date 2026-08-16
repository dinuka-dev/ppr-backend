# PPR Backend

AI-powered property-to-requirement matching backend.

## What it does

- **Normalization** - Standardizes raw property data and buyer requirements
- **Matching** - Scores properties against requirements using AI agents across criteria groups (location, building & space, planning & legal, others)
- **Configuration Adjustment** - Re-ranks stored scores with an approved matching configuration

## Setup

```bash
# Install dependencies
uv sync

# Copy and configure environment
cp .env.example .env
```

### Required environment variables

```env
OPENROUTER_API_KEY=
DATABASE_URL=
GOOGLE_MAPS_API_KEY=
```

`POSTGRESS_CONNECTION_URL` is also supported as a legacy alias for `DATABASE_URL`.
`GOOGLE_API_KEY` is also supported as an alias for `GOOGLE_MAPS_API_KEY`.

## Running

```bash
uv run python main.py
```

Runs all five jobs continuously in one backend process: normalize requirements,
normalize properties, requirement-first matching, property-first matching, and
configuration adjustment. Requirement-first and property-first pair scoring
share one process-wide concurrency limit.

### Run the controlled property-first database proof

With the property-first schema applied to the configured test database, run:

```bash
RUN_PROPERTY_FIRST_DATABASE_CONTRACT_TESTS=1 \
  uv run python -m unittest tests.test_property_first_end_to_end -v
```

The proof creates a two-requirement run, processes it with a deterministic
evaluator (no live AI or map calls), verifies the persisted terminal outcomes,
and removes its fixtures.

The data flow runs from the immutable requirement suggestion, to the approved
task snapshot, to qualification and ranking, and finally to stored-score
configuration adjustment. `normalization/matching_configuration.py` owns the
five universal mandatory criteria and their thresholds, `scoring/qualification.py`
applies the approved thresholds, and `adjust.py` reranks stored scores.

### Inspect one matching configuration in memory

The matching-configuration generator can be called without inserting or
updating a PostgreSQL requirement. Set `OPENROUTER_API_KEY`, replace the sample
dictionary with one complete imported requirement, and run:

```bash
uv run python - <<'PY'
import asyncio

from normalization.matching_configuration_agent import (
    create_matching_configuration_agent,
    generate_matching_configuration,
)

raw_requirement = {
    "operator": "Example operator",
    "location": "Bristol",
    "size": "8,000 to 12,000 sq ft",
    "parking_spaces": "At least 20 spaces are essential",
    "building_type": "A detached building is preferred",
}


async def main():
    agent = create_matching_configuration_agent()
    configuration = await generate_matching_configuration(
        raw_requirement,
        agent,
    )
    print(configuration.model_dump_json(indent=2))


asyncio.run(main())
PY
```

This makes one AI request using only the complete `raw_requirement` dictionary,
validates the nine operator-specific suggestions, adds the five Python-owned
universal criteria, and prints the complete fourteen-criterion configuration.
It performs no database operation.

### Run the complete live-AI normalization smoke proof

To exercise all three sequential agents with the three acceptance scenarios
without reading or writing PostgreSQL:

```bash
smoke_output="$(mktemp -d)"
uv run python scripts/smoke_requirement_normalization.py \
  --output-dir "$smoke_output"
```

The command prints and optionally saves the normalized location, normalized
size/use result, nine AI suggestions, final fourteen-entry configuration, call
order, and checks. The scenario definitions live in the script itself. It makes
live OpenRouter requests, so run it deliberately; it reads and writes no
PostgreSQL data.

### Verify the deployed Rightmove-to-PPR pipeline

**This proof is out of date and will fail. Do not rely on it during a
deployment or cutover until it is rewritten.**

It finds a run's properties by joining `properties` to `properties_batches` on
`properties.batch_id`. Both the table and the column were removed when ingestion
runs became summary-only records, and per-run property membership was dropped
deliberately, so a run's exact property list can no longer be queried at all.
The rewrite therefore needs a different approach: read the accepted counts from
`property_ingestion_runs` by `batch_reference`, then identify the observed
properties by source and an observation window over `last_seen_at`. That change
should be made and tested during the deployment rehearsal, where the deployed
services it needs are actually available.

The rest of this section describes the proof's intended behaviour once it works
again. After all three services are deployed, run it deliberately from an
operator machine:

```bash
RUN_RIGHTMOVE_PPR_SMOKE=1 \
RIGHTMOVE_SMOKE_SCRAPER_RUN_URL=https://scraper.example/v1/scrapers/rightmove/run \
RIGHTMOVE_SMOKE_SCRAPER_API_TOKEN=... \
RIGHTMOVE_SMOKE_DATABASE_URL=postgresql://... \
uv run python -m scripts.verify_live_rightmove_pipeline
```

Required deployment configuration:

- the scraper is deployed with `DATABASE_URL`, an enabled `rightmove` source,
  its inbound `SCRAPER_API_TOKEN`, and the frontend's full
  `POST /api/properties/ingestion` URL in `PPR_INGESTION_URL`;
- the scraper's outbound `PPR_INGESTION_TOKEN` exactly matches the frontend's
  inbound `PPR_INGESTION_TOKEN`;
- the database named by `RIGHTMOVE_SMOKE_DATABASE_URL` has the current schema;
- the ordinary backend worker is deployed with that same database and a valid
  `GOOGLE_MAPS_API_KEY` for listings that require geocoding.

The exact `RUN_RIGHTMOVE_PPR_SMOKE=1` opt-in is mandatory and is checked before
any connection or request. This command makes live Rightmove requests through
the deployed scraper and writes genuine property rows through the deployed PPR
receiver. It waits for the correlated friendly batch, observes its rows pending
normal processing, waits for the ordinary worker, and then verifies the property
browser query, both matching-selection directions, and the real availability
gate. It prints only safe batch/property identifiers and counts; it never prints
tokens, request headers, submitted batches, source diagnostics, or database
credentials.

The successful batch is deliberately retained. The proof contains no historical
or empty-batch cleanup. It is a standalone operator command, is not called by
the default frontend, backend, or scraper test suites, and is not suitable for
continuous integration. Optional positive-second settings
`RIGHTMOVE_SMOKE_INGESTION_TIMEOUT_SECONDS`,
`RIGHTMOVE_SMOKE_NORMALIZATION_TIMEOUT_SECONDS`, and
`RIGHTMOVE_SMOKE_POLL_INTERVAL_SECONDS` override the conservative polling
defaults.

## Database schema

This worker shares one PostgreSQL database with the dashboard and the scraper
service. It never creates or changes schema.

The complete, executable schema is `ppr-frontend/schema.sql`. Build an empty
database with `psql "$DATABASE_URL" --file=schema.sql`, and regenerate that file
from the frontend repository after any schema change. `tables-schema.md` in this
repository is derived commentary explaining what the tables mean; where it
disagrees with `schema.sql`, `schema.sql` is correct.

## Dokploy deployment

This project is a background worker, not an HTTP API. Deploy it as a Dockerfile application without a domain, exposed port, or HTTP health check.

1. Push this repository to your Git provider.
2. In Dokploy, create a new Application from the Git repository.
3. Set the build type to `Dockerfile`.
4. Use `/` as the build path and `Dockerfile` as the Dockerfile path.
5. Add these environment variables in Dokploy:

```env
OPENROUTER_API_KEY=...
DATABASE_URL=postgresql://user:password@host:5432/database
GOOGLE_MAPS_API_KEY=...
```

6. Deploy the application.

Recommended Dokploy settings:

- Domains: none
- Ports: none
- Replicas: `1`
- Restart policy: restart on failure / any failure
- HTTP health check: disabled, unless this project later adds an HTTP health endpoint

For large VPS deployments, consider building and publishing the Docker image in CI and letting Dokploy pull the image, so the VPS does not spend CPU/RAM building dependencies during deployment.
