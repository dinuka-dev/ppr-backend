import asyncio
import inspect
from datetime import datetime
from match import matching
from configuration_adjustment import configuration_adjustment
from normalize import normalize_requirements, normalize_properties
from agents import configure_observability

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
    jobs = [
        ("matching_job", matching),
        ("configuration_adjustment_job", configuration_adjustment),
        ("normalize_requirements_job", normalize_requirements),
        ("normalize_properties_job", normalize_properties)
    ]

    await asyncio.gather(
        *(run_every_after_finish(name, func, 120) for name, func in jobs)
    )
    

if __name__ == "__main__":
    # configure_observability()
    asyncio.run(main())
