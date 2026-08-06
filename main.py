import asyncio
import inspect
from datetime import datetime

from agents import configure_observability
from configuration_adjustment import configuration_adjustment
from match import matching
from normalize import normalize_requirements, normalize_properties
from property_first.worker import poll_property_first_runs


RECURRING_JOBS = (
    ("matching_job", matching),
    ("property_first_matching_job", poll_property_first_runs),
    ("configuration_adjustment_job", configuration_adjustment),
    ("normalize_requirements_job", normalize_requirements),
    ("normalize_properties_job", normalize_properties),
)


async def run_every_after_finish(name, func, delay_seconds=120):
    while True:
        started = datetime.now()
        print(f"[{started:%Y-%m-%d %H:%M:%S}] Starting {name}")

        try:
            result = func()

            if inspect.isawaitable(result):
                await result

        except Exception as e:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {name} failed: {e}")

        finished = datetime.now()
        print(f"[{finished:%Y-%m-%d %H:%M:%S}] Finished {name}")

        await asyncio.sleep(delay_seconds)


async def main():
    await asyncio.gather(
        *(
            run_every_after_finish(name, func, 120)
            for name, func in RECURRING_JOBS
        )
    )


if __name__ == "__main__":
    # configure_observability()
    asyncio.run(main())
