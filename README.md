# Stat Moose

Compare two basketball players over the same stretch of their careers. Then change what counts and see if the result holds up.

In the **offline demo**, Eli Mercer leads Jonas Vale in 22 categories to 21. Switch from **Per game** to **Per 36 minutes** and Vale takes the lead. Both players and all 40 games are fictional. The calculator, filters, shot charts and game-by-game controls are the same ones used for real comparisons.

![Stat Moose demo comparing Mercer and Vale, with a table showing how game exclusions change the result](docs/comparison.png)

## Try it locally

Use Linux, macOS or WSL with [uv](https://docs.astral.sh/uv/). The project requires Python 3.12 or newer; uv can install it for you.

```sh
git clone https://github.com/chrisblaschke/stat-moose.git
cd stat-moose
uv run --locked uvicorn app:app --host 127.0.0.1 --port 8478
```

Open [localhost:8478](http://127.0.0.1:8478). After dependency installation, the demo needs no internet connection, API keys, model or sports database. Try **Leave out**, change the scoring basis, or scroll down and uncheck a single game. A solid dot means the lead held up in at least 90% of 300 resamples.

## Use real data

**Player search, sports Q&A and live comparisons require separate setup.** The repository includes the source, not a copy of the providers’ databases. See [data sources, permissions and setup](docs/DATA.md) before enabling live mode. Use a trusted local machine: the app has no sign-in or public traffic limits.

With the appropriate data you can:

- Compare the first *N* games, individual seasons, careers or playoffs. Inspect how garbage time, injuries and early exits affect the outcome.
- Ask questions like “Who scored the most points in the 1986-87 season?” or “Michael Jordan career points.” Check the interpretation, adjust filters and sort the results.
- Explore historical box scores back to 1946–47. Play-by-play starts in 2002–03 and coverage varies. See [known gaps](docs/KNOWN_GAPS.md).

### How an answer is calculated

The default reader uses local rules. It turns a question into a structured query, not an answer. `ask.py` checks the query and selects the records in DuckDB. For NBA comparisons, `engine.py` replays substitutions and possessions. `ask_calc.js` runs the browser’s own stat formulas under Node.js so rates come from the same totals in both views.

An optional model can interpret more complex questions. To use it in live mode, configure your own [Pi CLI](https://pi.dev/), put `pi` on `PATH`, and set `ASK_READER=model` and `ASK_MODEL=provider/model` to a configured model ID. `ASK_THINK` defaults to `low`. Questions and follow-up context go to that provider and may incur charges. Model readings are cached locally in `cache/ask_model.db`. The model does not supply the statistics.

## Check the installation

With Node.js on `PATH`, run `uv run --locked python smoke.py`. This offline check loads the demo, verifies both scoring averages against the box scores, tests question parsing and checks JavaScript syntax. The larger historical and provider checks require data and may access external services.

## Credits

Stat Moose is an independent project, not affiliated with StatMuse, any league or any data provider. [Inter](static/inter.LICENSE) and [Lucide](static/lucide.LICENSE) are included under their respective licenses. Third-party data remains subject to the [source providers’ terms](docs/DATA.md).
