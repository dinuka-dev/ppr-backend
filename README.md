# PPR Backend

AI-powered property-to-requirement matching backend.

## What it does

- **Normalization** - Standardizes raw property data and buyer requirements
- **Matching** - Scores properties against requirements using AI agents across criteria groups (location, building & space, planning & legal, others)
- **Weight Adjustment** - Tunes scoring weights over time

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

Runs all four jobs continuously on a loop: normalize requirements, normalize properties, matching, and weight adjustment.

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
