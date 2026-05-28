# PPR Backend

AI-powered property-to-requirement matching backend.

## What it does

- **Normalization** — Standardizes raw property data and buyer requirements
- **Matching** — Scores properties against requirements using AI agents across criteria groups (location, building & space, planning & legal, others)
- **Weight Adjustment** — Tunes scoring weights over time

## Setup

```bash
# Install dependencies
uv sync

# Copy and configure environment
cp .env.example .env
```

### Required environment variables

```
OPENROUTER_API_KEY=
DATABASE_URL=
GOOGLE_MAPS_API_KEY=
```

## Running

```bash
python main.py
```

Runs all four jobs continuously on a loop (normalize requirements, normalize properties, matching, weight adjustment).
