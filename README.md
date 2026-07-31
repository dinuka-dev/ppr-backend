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

For the complete data flow from the immutable requirement suggestion to the
approved task snapshot, normal qualification and ranking, and stored-score
configuration adjustment, see
[Approved matching configuration workflow](docs/matching-configuration-workflow.md).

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
order, and checks. See the
[workflow guide](docs/requirement-normalization-workflow.md#running-the-live-smoke-proof-safely)
for the scenario definitions and safety details.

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
