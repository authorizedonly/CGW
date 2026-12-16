# Development guide

## Setup and checks

Use Python 3.12, the version used by GitHub Actions:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m ruff format --check .
python -m unittest discover -s tests -q
```

Use `python -m ruff format .` to apply formatting and `python -m ruff check --fix .` for safe automatic lint fixes. The pinned development dependency and `pyproject.toml` keep local checks consistent with the separate `quality.yml` workflow. The selected rules cover imports, Python errors and multi-statement lines; passing them is not a guarantee of correctness. The production schedule and its dependencies remain separate. The quality workflow uses no Discord credentials and does not send messages.

## Code map

- `bot.py`: source selection, report formatting, strike/3D/scenario visualization, Discord delivery and orchestration. Sections mark these responsibilities; the public functions remain in place for existing callers and tests.
- `sources.py`: public REST adapters, modelled per-instrument GEX and aggregates.
- `market_stream.py`: Deribit mark stream and missing-instrument ticker fallback.
- `synchronized_snapshot.py`: bounded, explicitly DEGRADED assembly and per-instrument reconciliation inputs. This is not proof of synchronized field observation times.
- `gamma_profile.py`: fixed-input scenario model, root finding, reconciliation and stability gates.
- `*_diagnostics.py`: public-data investigations, separate from Discord delivery. `tests/` holds mocked and synthetic unit tests.
- `.github/workflows/gamma.yml`: scheduled bot and optional Pages deployment; `.github/workflows/quality.yml`: lint and regression checks only.

When changing an input or model, preserve the same snapshot across report and charts, update relevant tests and document new limitations. Do not use test runs to send to Discord. The live public diagnostics require network access; successful unit tests alone do not establish exchange availability, visual correctness or model accuracy. See `ZERO_GAMMA_SOLUTION.md` and `FORENSIC_AUDIT.md` for quality and financial assumptions.
