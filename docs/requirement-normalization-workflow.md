# Requirement normalization and matching configuration

This guide explains the complete requirement-normalization workflow from the
raw imported requirement to the one atomic PostgreSQL update. It describes the
current backend behaviour; the generated configuration is stored for later
use, but this workflow does not change matching, ranking, matching-task,
configuration adjustment, or frontend behaviour.

## The short version

For each requirement whose `normalized` column is `false`, the worker:

1. sends the location field to the location-normalization agent;
2. after that succeeds, sends the size, outdoor-space, parking, use-class, and
   planning fields to the size/use-normalization agent;
3. after that succeeds, sends the complete untouched raw requirement to the
   matching-configuration agent;
4. strictly validates the nine AI-managed configuration suggestions;
5. uses Python to add the five fixed universal criteria and validates all
   fourteen entries;
6. builds one complete in-memory payload; and
7. writes the normalized fields and configuration in one PostgreSQL
   transaction.

The calls are deliberately sequential:

```text
raw requirement
    |
    +--> location AI ---------> normalized_location
    |
    +--> size/use AI ---------> normalized_size_and_use
    |
    +--> configuration AI ---> 9 strictly validated suggestions
                                    |
                                    + 5 Python-owned entries
                                    |
                                    v
                              14-entry configuration
    |
    +--> one complete payload --> one transactional database update
```

The first two agents receive focused subsets because they extract specific
facts. The configuration agent receives the complete original dictionary
because priority and mandatory wording can appear in any imported field. It
does not receive another agent's interpretation.

## Input and output

`normalize_requirements()` reads full rows from `requirements` where
`normalized = false`. The workflow uses the row's `raw_data` JSON object. That
object must contain these keys for the two existing focused prompts:

- `location`
- `size`
- `outdoor_space`
- `parking_spaces`
- `use_class`
- `planning_restriction_minimum_requirement`

It may contain any additional JSON-serializable imported fields. Those extra
fields are invisible to the first two agents but are included in the complete
configuration-agent input.

After all three AI calls and all validation succeed,
`process_a_requirement()` returns this database-ready shape:

```json
{
  "normalized": true,
  "raw_data": {
    "operator": "Example operator",
    "location": "Bristol"
  },
  "normalized_location": {},
  "normalized_size_and_use": {},
  "suggested_matching_configuration": {
    "criteria": []
  }
}
```

The abbreviated empty objects above show the top-level contract only.
`normalized_location` and `normalized_size_and_use` contain the complete
JSON-ready outputs defined by `LocationExtractionSchema` and
`SizeAndUseExtractionSchema`. `suggested_matching_configuration.criteria`
contains the fourteen complete entries shown later in this guide.

## The three AI calls

### 1. Location normalization

`format_raw_fields()` converts only `raw_data["location"]` into the existing
Markdown-style prompt. `location_agent.run()` receives that prompt and returns
a Pydantic-AI result whose `output` is a validated
`LocationExtractionSchema`. The agent can use `LOCATION_TOOLS` to resolve
usable geographic anchors.

Nothing has been written to PostgreSQL at this point.

### 2. Size and use normalization

Only after the location call returns, `format_raw_fields()` builds a second
prompt from size, outdoor space, parking, use class, and minimum planning
restriction. `size_and_use_agent.run()` returns a result whose `output` is a
validated `SizeAndUseExtractionSchema`.

Nothing has been written to PostgreSQL at this point either.

### 3. Matching-configuration generation

Only after the size/use call returns,
`generate_matching_configuration(raw_data, configuration_agent)` runs.
`serialize_raw_requirement()` first JSON-serializes the complete original
dictionary. The configuration agent then returns exactly one suggestion for
each operator-specific criterion:

- `outside_space`
- `site_footprint`
- `parking`
- `building_type`
- `use_class`
- `planning_restrictions`
- `current_use`
- `occupational_status`
- `conversion_complexity`

The AI decides two independent things for each criterion:

- `mandatory` answers “does failure make this property unsuitable?”
- `weight` answers “how much should this criterion influence ranking?”

A preference can therefore have a high weight without becoming mandatory.
When no priority is supplied, weight `50` is the neutral choice.

## Strict validation and Python merge

The AI output is not trusted as stored data merely because it is JSON. Google
models used through OpenRouter require enum values to use a string wire format,
so `MatchingConfigurationAgentOutput` permits only the four exact weight
strings `"25"`, `"50"`, `"75"`, and `"100"`. The same provider compatibility
layer can represent JSON null as the exact string `"null"`.
`prepare_suggestions_for_strict_validation()` converts those already
provider-validated weight values to integers and the null sentinel to `None`
in a new dictionary. A plain dictionary with these wire strings does not
receive this conversion and is rejected.

`MatchingConfigurationSuggestions.model_validate()` then enforces all of
these rules before the merge:

- the outer object contains only `criteria`;
- `criteria` is a list of exactly nine entries;
- every operator-specific criterion occurs exactly once;
- missing, duplicate, unknown, or malformed criteria are rejected;
- each entry contains only `criterion`, `weight`, `weight_reason`,
  `mandatory`, and `mandatory_reason`;
- weights are real integers and one of `25`, `50`, `75`, or `100`;
- reasons are nonblank and no longer than 160 characters;
- `mandatory_reason` is present exactly when `mandatory` is `true`; and
- values use strict types, so values such as `"50"`, `50.0`, and `true` are
  not accepted as weights.

`merge_matching_configuration()` validates again at its public boundary,
indexes the suggestions by canonical criterion name, and starts with five
Python-owned universal entries:

- `locality`
- `micro_location`
- `transport`
- `demand`
- `property_size`

Every universal entry is mandatory, has weight `100`, uses mandatory threshold
`8.0`, and has a fixed Python-owned reason. The AI cannot override these
values.

Python then walks the nine canonical operator-specific names in order.
`build_operator_criterion_configuration()` copies each validated suggestion,
adds `source = "ai_suggestion"`, and sets `mandatory_threshold` to `8.0` only
when the suggestion is mandatory. Finally, `MatchingConfiguration` checks that
the complete list contains each of the fourteen canonical criteria exactly
once and that every entry's criterion, source, mandatory state, threshold,
weight, and reasons agree.

## Function map

| Function or validation boundary | Receives | Returns | What it changes | What may fail or raise |
| --- | --- | --- | --- | --- |
| `normalize_requirements()` in `normalize.py` | No arguments; reads unnormalized requirement rows | No meaningful return value; prints a completion count | Creates three reusable agents, calls AI, and asks the database boundary to update successful rows | Database reads, agent creation, any child step, or the database update can raise; the loop catches errors, counts them, and retries the still-unprocessed first row up to `MAX_REPEAT_ERRORS` |
| `get_requirements_for_normalization()` in `utils/db.py` | No arguments | All rows where `normalized = false` | Opens and closes a read connection only | Missing/bad database configuration and SQL/connection failures propagate |
| `create_normalization_agent()` in `agents.py` | Agent name, instructions, output schema, and optional tools | A configured Pydantic-AI `Agent` | Creates an in-memory client/agent object; no requirement row changes | Invalid model/provider setup may fail during creation or use |
| `create_matching_configuration_agent()` in `normalization/matching_configuration_agent.py` | No arguments | The dedicated agent configured with `MATCHING_CONFIGURATION_PROMPT` and native structured output validated as `MatchingConfigurationAgentOutput` | Creates an in-memory agent only | Agent factory errors propagate |
| `process_a_requirement()` in `normalize.py` | The original raw dictionary and the three agents | One complete database-ready dictionary | Makes three external AI calls; does not write to PostgreSQL and does not mutate the raw dictionary | Missing focused raw keys, AI/tool failures, output-schema errors, serialization errors, matching-configuration validation errors, and merge errors all propagate |
| `format_raw_fields()` in `utils/utils.py` | Raw dictionary, selected key names, formatting method | One prompt string | Nothing | A missing selected key raises `KeyError`; incompatible inputs can raise normal Python conversion errors |
| `location_agent.run()` | Focused location prompt | Result containing validated `LocationExtractionSchema` output | Makes an AI request and may call the location tool; no database change | Provider/network/tool errors and schema-validation errors propagate |
| `size_and_use_agent.run()` | Focused size/use prompt | Result containing validated `SizeAndUseExtractionSchema` output | Makes an AI request; no database change | Provider/network and schema-validation errors propagate |
| `generate_matching_configuration()` in `normalization/matching_configuration_agent.py` | Complete raw dictionary and configuration agent | Validated `MatchingConfiguration` with fourteen entries | Makes the third AI request; no database change | Serialization, provider/network, suggestion-validation, and merge-validation errors propagate |
| `serialize_raw_requirement()` | Complete raw dictionary | Stable, readable JSON text | Nothing | Non-dictionaries raise `TypeError`; non-JSON values raise `ValueError`; the agent is not called in either case |
| `configuration_agent.run()` | Serialized complete raw requirement | Result containing nine provider-wire suggestions | Makes an AI request; no database change | Provider/network errors or Pydantic-AI output errors propagate |
| `prepare_suggestions_for_strict_validation()` | Agent output | A new suggestion dictionary with the four allowed provider weight strings converted to integers and exact `"null"` sentinels converted to `None`; non-wire values are returned unchanged for strict rejection | Builds a new dictionary only | The typed wire model makes other weight values unreachable; unexpected malformed data is rejected by the next boundary |
| `MatchingConfigurationSuggestions.model_validate()` | AI result output or an already typed suggestion set | Strict typed nine-entry suggestion model | Nothing | Any coverage, field, type, weight, reason, or mandatory/reason inconsistency raises `ValidationError` |
| `clean_reason()` | A reason string and its field name | Trimmed nonblank string | Nothing | Blank text raises `ValueError`, reported through Pydantic as `ValidationError` |
| `require_integer_weight()` | Candidate weight | The same integer | Nothing | Booleans, floats, strings, and other non-integers raise `ValueError` |
| `merge_matching_configuration()` in `normalization/matching_configuration.py` | Typed suggestions or a raw suggestion dictionary | Complete validated `MatchingConfiguration` | Builds new in-memory objects only | Revalidation or complete-configuration validation raises `ValidationError` |
| `build_universal_criterion_configurations()` | No arguments | Five new fixed entries | Builds a fresh list only | Internal model validation would raise if the Python-owned constants became inconsistent |
| `build_operator_criterion_configuration()` | One validated operator suggestion | One complete criterion entry | Builds a new object and derives its threshold/source | Complete-entry validation raises if the suggestion and derived fields conflict |
| `MatchingCriterionConfiguration` validation | One complete criterion entry | Frozen validated entry | Nothing | Invalid source/criterion combinations, weights, reasons, mandatory states, or thresholds raise `ValidationError` |
| `MatchingConfiguration` validation | Complete criteria list | Frozen fourteen-entry model | Nothing | Wrong count, duplicates, or missing canonical criteria raise `ValidationError` |
| `model_dump()` calls in `process_a_requirement()` | Validated agent/model objects | Plain JSON-ready dictionaries | Nothing | Unexpected non-model outputs can raise attribute/type errors |
| `update_requirement()` in `utils/db.py` | Requirement UUID and the complete payload | `True` when a row was updated, otherwise `False` | In one transaction, updates normalized scalar columns plus `normalized_location`, `normalized_size_and_use`, `suggested_matching_configuration`, and `updated_at`; it preserves the row's existing `raw_data` | Missing ID raises `ValueError`; connection/SQL/JSON adaptation failures roll back and re-raise |
| `db_connection()` in `utils/db.py` | Connection URL from environment | PostgreSQL connection | Opens a connection | Missing URL raises `ValueError`; connection errors propagate |

## The main workflow, statement by statement

### `process_a_requirement()`

1. `location_user_prompt = format_raw_fields(...)` reads the location key and
   builds the first focused prompt.
2. `size_and_use_user_prompt = format_raw_fields(...)` reads the five existing
   physical/planning keys and builds the second focused prompt.
3. `await location_agent.run(...)` completes the first AI call. `await` means
   the next statement cannot start until this one finishes.
4. `await size_and_use_agent.run(...)` completes the second AI call.
5. `await generate_matching_configuration(...)` passes the untouched complete
   raw dictionary into the third path. That path serializes it, awaits the
   agent, converts the provider's enumerated weight strings to integers,
   validates nine strict domain suggestions, merges five universal entries,
   and validates fourteen complete entries before returning.
6. The return statement is reached only after all prior statements succeed. It
   sets `normalized` to `true`, retains the original raw dictionary, converts
   the two existing typed normalized outputs to dictionaries, and converts the
   complete matching configuration to JSON-ready values.

There is no `try` block and no database function in this function. A failure
stops execution immediately, so a partial payload cannot escape as a success.

### The persistence part of `normalize_requirements()`

1. `get_requirements_for_normalization()` takes a snapshot of rows still
   available for normalization.
2. The empty-list check exits early when there is no work.
3. The two existing normalization agents and the dedicated configuration agent
   are created once, outside the loop.
4. `normalized_count` and `repeat_errors` start at zero.
5. The `while` condition stops when the in-memory work list is empty or three
   caught errors have occurred.
6. `raw_data = requirements[0]["raw_data"]` always selects the first row that
   has not yet been successfully persisted.
7. `await process_a_requirement(...)` must produce the whole in-memory payload
   before execution can reach database code.
8. `update_requirement(...)` receives the row ID and whole payload. Its
   `SELECT`, value preparation, `UPDATE ... RETURNING`, and commit form one
   transaction. A SQL failure rolls back.
9. `if not updated` converts a missing/non-updated row into an ordinary failure
   instead of reporting false success.
10. `requirements.pop(0)` removes the row from the local work list only after
    the confirmed database update.
11. `normalized_count += 1` records only confirmed success.
12. The `except` block prints the error and increments `repeat_errors`. Because
    it does not pop the row, that database row remains `normalized = false` and
    available for this loop or a later worker run.
13. The final print reports confirmed updates and caught failures.

## All-or-nothing failure behaviour

The atomic boundary is the requirement database row:

- If any AI call fails, a later AI call is not started and no database call is
  made.
- If strict validation or the Python merge fails, no database call is made.
- If JSON conversion fails, no database call is made.
- If PostgreSQL fails during the update, `update_requirement()` rolls back the
  transaction and re-raises.
- If PostgreSQL reports that no row was updated, the worker treats that as a
  failure.
- Only a successful transaction sets `normalized = true` and stores all
  normalized/configuration fields together.

External AI requests cannot be rolled back, but they do not create partial
requirement data in PostgreSQL. The worker retries failed work and stops after
the existing repeat-error limit, leaving the row eligible for a later run.

## Complete representative stored configuration

This is a representative `suggested_matching_configuration` JSON value. It
shows one explicit additional mandatory criterion (`parking`), preferences
with ranking influence, and neutral weights where the requirement was silent.
AI reason wording varies between live runs, but the shape, canonical order,
allowed values, fixed universal entries, and validation rules do not.

```json
{
  "criteria": [
    {
      "criterion": "locality",
      "weight": 100,
      "weight_reason": "Universal mandatory criteria always have maximum ranking influence.",
      "mandatory": true,
      "mandatory_reason": "Every property must suit the requirement's target locality.",
      "mandatory_threshold": 8.0,
      "source": "universal_mandatory"
    },
    {
      "criterion": "micro_location",
      "weight": 100,
      "weight_reason": "Universal mandatory criteria always have maximum ranking influence.",
      "mandatory": true,
      "mandatory_reason": "Every property must suit the requirement's immediate local setting.",
      "mandatory_threshold": 8.0,
      "source": "universal_mandatory"
    },
    {
      "criterion": "transport",
      "weight": 100,
      "weight_reason": "Universal mandatory criteria always have maximum ranking influence.",
      "mandatory": true,
      "mandatory_reason": "Every property must meet the requirement's transport needs.",
      "mandatory_threshold": 8.0,
      "source": "universal_mandatory"
    },
    {
      "criterion": "demand",
      "weight": 100,
      "weight_reason": "Universal mandatory criteria always have maximum ranking influence.",
      "mandatory": true,
      "mandatory_reason": "Every property must show suitable operator demand.",
      "mandatory_threshold": 8.0,
      "source": "universal_mandatory"
    },
    {
      "criterion": "property_size",
      "weight": 100,
      "weight_reason": "Universal mandatory criteria always have maximum ranking influence.",
      "mandatory": true,
      "mandatory_reason": "Every property must meet the requirement's size needs.",
      "mandatory_threshold": 8.0,
      "source": "universal_mandatory"
    },
    {
      "criterion": "outside_space",
      "weight": 75,
      "weight_reason": "The requirement prefers outdoor space.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "site_footprint",
      "weight": 50,
      "weight_reason": "The requirement gives no clear site priority.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "parking",
      "weight": 100,
      "weight_reason": "The parking minimum is an explicit highest priority.",
      "mandatory": true,
      "mandatory_reason": "At least twenty on-site spaces are required.",
      "mandatory_threshold": 8.0,
      "source": "ai_suggestion"
    },
    {
      "criterion": "building_type",
      "weight": 50,
      "weight_reason": "The requirement gives no building-format priority.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "use_class",
      "weight": 50,
      "weight_reason": "The requirement does not specify a use class.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "planning_restrictions",
      "weight": 50,
      "weight_reason": "The requirement states no planning restriction.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "current_use",
      "weight": 50,
      "weight_reason": "The requirement gives no current-use priority.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "occupational_status",
      "weight": 50,
      "weight_reason": "The requirement gives no occupancy priority.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    },
    {
      "criterion": "conversion_complexity",
      "weight": 50,
      "weight_reason": "The requirement gives no conversion priority.",
      "mandatory": false,
      "mandatory_reason": null,
      "mandatory_threshold": null,
      "source": "ai_suggestion"
    }
  ]
}
```

Each entry has seven fields:

| Field | Plain-language meaning |
| --- | --- |
| `criterion` | The stable machine name of the thing being judged. |
| `weight` | Ranking influence: `25` low, `50` neutral, `75` high, `100` highest. It does not by itself make a criterion pass/fail. |
| `weight_reason` | A short explanation of why that ranking influence was chosen. |
| `mandatory` | Whether failing this criterion makes the property unsuitable. |
| `mandatory_reason` | The short requirement-grounded reason for a mandatory decision; it is `null` when the criterion is not mandatory. |
| `mandatory_threshold` | The minimum acceptable matching score for a mandatory criterion. It is `8.0` when mandatory and `null` otherwise. |
| `source` | `universal_mandatory` means Python owns the entry; `ai_suggestion` means the AI supplied the five suggestion fields and Python completed the entry. |

## Running the live smoke proof safely

The smoke runner exercises the real three-agent in-memory path with:

1. one explicit additional mandatory criterion;
2. preferences but no additional mandatory criterion; and
3. little operator-specific priority information, where all nine AI weights
   should be neutral.

From `ppr-backend`, with `OPENROUTER_API_KEY` and
`GOOGLE_MAPS_API_KEY` configured:

```bash
smoke_output="$(mktemp -d)"
uv run python scripts/smoke_requirement_normalization.py \
  --output-dir "$smoke_output"
```

Each JSON evidence file contains:

- the original raw requirement;
- the observed three-call order;
- both normalized outputs;
- the nine AI suggestion fields before Python-owned completion;
- the final database-ready fourteen-entry configuration; and
- explicit invariant/scenario checks.

The runner imports and calls `process_a_requirement()` directly. It never calls
`get_requirements_for_normalization()`, `insert_requirement()`,
`update_requirement()`, or any other database function, so there is no test
row to clean up and no PostgreSQL residue. The optional output directory is
only for inspectable local JSON evidence. The runner uses low reasoning and
caps each smoke response at 8,192 tokens, which is ample for these small
structured outputs and keeps a proof run inexpensive; these per-run overrides
do not change the production agents.
