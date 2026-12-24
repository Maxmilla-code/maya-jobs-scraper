"""The job sources. Each module exposes the same small interface, which scraper.py relies on:

    NAME                     the key used in config/sources.yaml and stored in each job's `source`
    fetch(cfg, http) -> raw  network I/O: returns the raw API records
    parse(raw) -> [job]      pure function: raw records to jobs in the shared schema (normalize.make_job)

Board sources (Greenhouse, Lever) also expose fetch_with_status(), which additionally reports which
boards answered, so the pipeline can tell "the job closed" from "the board was down".

To add a source: create a module with that interface, add it to REGISTRY below and to SOURCES in
normalize.py, add a block in config/sources.yaml, and add a fixture and a parse test in tests/.
"""

from sources import greenhouse, himalayas, lever, remotejobs

REGISTRY = {module.NAME: module for module in (himalayas, remotejobs, greenhouse, lever)}
