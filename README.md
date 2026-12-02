# Shop Air

Shop Air is an interactive thermodynamics laboratory written for AME 310. A shop air compressor and an
aftercooler (steady-flow devices) fill a receiver tank (a transient control volume) that feeds air tools, and the
player builds, runs and tunes that plant in missions, in free play, or in Build mode with parts of their own
choosing. Every number on screen comes from the `airlab` engine, which applies the ideal-gas model, the energy
equation for a control volume and isentropic efficiency, and the Validation screen checks the engine against
hand calculations.

## Run the app

Python 3.12 or newer is needed (the pinned numpy and scipy do not install on older versions). From this folder,
on Windows:

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
streamlit run app.py
```

On macOS or Linux the second line is `source .venv/bin/activate`.

Streamlit prints the address to open, normally http://localhost:8501. The menu leads to Missions, Free play,
Build, Compare runs, Validation and How it works.

The engine's checks can also be run without the app:

```
python -m airlab.validation
```

It prints every check with its expected and computed value and ends with the number that passed.

## Run the tests

The tests need the development requirements, which include requirements.txt:

```
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m airlab.validation
python -m pytest tests/e2e -m e2e -q
```

1. `pytest -q` runs the unit tests of the engine, the game layer and the interface helpers. It skips the
   browser tests.
2. `airlab.validation` runs the engine checks described above.
3. `pytest tests/e2e -m e2e -q` runs the browser tests. Each module starts its own Streamlit server on a free
   port and drives the app in a headless Google Chrome through Playwright. Google Chrome must be installed
   (`python -m playwright install chrome` installs it). The test harness starts the server with the Python
   of `.venv` in this folder, so the virtual environment must be created there, as above. The suite takes about
   20 minutes.

## Reproduce the report's numbers

With the development requirements installed:

```
python -m investigations.run
```

This runs the seven investigations (four on the base plant, one with its own stated conditions, two on the
Build-mode parts), the base-plant histories and the validation summary, and writes
`investigations/results.json` and the figures in `investigations/figures/`. The engine has no randomness, so
two runs give the same file.

## Folder layout

- `app.py`: the Streamlit entry point; it routes between the screens.
- `airlab/`: the engine (properties, compressor, aftercooler, tank, plant, validation) and the game layer
  (catalog, costs, stats, alarms, missions, scoring, game). It does not import Streamlit or Plotly.
- `ui/`: the interface. The live plant is one SVG scene (`scene.html`, `scene.css`, `scene.js`) driven by
  `play.py`; `pages/` holds Compare, Validation and How it works.
- `investigations/`: the script behind the report's investigations and figures.
- `tests/`: unit tests; `tests/e2e/` holds the browser tests and their harness.
- `.streamlit/config.toml`: the app's theme and client settings.
- `requirements.txt`: what the app needs to run. `requirements-dev.txt`: what the tests, the investigations and
  the deliverable builders need in addition.
