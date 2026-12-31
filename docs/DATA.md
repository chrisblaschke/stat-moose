# Running with live sports data

The default demo needs no provider files. Live mode uses local NBA tables **and** on-demand requests; it is not an offline server. The source repository does not include the provider data or grant rights to it. Keep local files out of Git. Combining sources does not grant redistribution rights.

Use a POSIX system (the request queue uses `fcntl`), Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js on `PATH` for the shared stat calculator, and system time-zone data. Run commands from the repository root:

```sh
uv sync --locked
node --version
uv run python setup_data.py check
```

The check itself makes no provider requests. It reports missing files and exits nonzero on a clean checkout. Choose **one** of the two paths below, then check again before starting the server.

## A. Restore an authorized snapshot

Copy these files from a compatible build you are allowed to use. Preserve the paths, including `cache/ask/`. Use matching versions of the player IDs, games and season tables. Arbitrary CSVs renamed to these paths won't work.

| Required files | Contents | Producer |
| --- | --- | --- |
| `data/players.json.gz`, `data/teams.json.gz`, `data/league.json.gz` | Player index, historical team totals and league averages | `bref.py seed` |
| `ask_history.json.gz` | Awards, champions and playoff series including early game dates | `ask_data.py history` |
| `data/games.parquet`, `data/complete.parquet`, `data/gaps.json.gz`, `data/refused.json.gz` | Early box scores, coverage checks and exceptions | `old_games.py` |
| `cache/ask/box.parquet`, `cache/ask/old.parquet` | Modern box scores and historical season totals | `ask_data.py build` |

If available, restore the rest of `cache/ask/` from the same build, particularly `old.v`, `seeds.json` and `pbp/`. Copy whole play-by-play seasons together: `YYYY.keys.npy` needs its matching `YYYY.rows.npy` and `YYYY.bpm.npy`. Split, shot, lead and margin tables provide additional filters. These can be large. Don't copy other people's model caches, credentials or private logs.

## B. Build from permitted sources

**Check access first.** Only run network builders if your use, including automated retrieval, caching and any public display, is permitted by each provider. Check current terms, attribution requirements and rate limits. Having access to a web page does not imply permission for bulk retrieval. If access is denied or throttled, stop and follow the provider's guidance. Use an authorized snapshot or the demo if you cannot obtain the inputs. No credentials, subscription or dataset license are supplied.

- [Basketball Reference](https://www.basketball-reference.com/) supplies historical indexes, season tables, awards and playoff records. See [Sports Reference data use](https://www.sports-reference.com/data_use.html) and [bot traffic policy](https://www.sports-reference.com/bot-traffic.html). The shared queue spaces page reads; this is not a grant of access.
- [Eoin Moore's historical NBA dataset on Kaggle](https://www.kaggle.com/datasets/eoinamoore/historical-nba-data-and-player-box-scores) supplies early boxes. To supply inputs yourself, place the unzipped `Players.csv`, `PlayerStatistics.csv` and `TeamStatistics.csv` in `cache/source/` **before building**. `old_games.py` tries Kaggle's download endpoint for absent files. If it returns a sign-in page or an archive instead of CSV, use the provider's authorized export and replace the invalid files.
- [sportsdataverse-data releases](https://github.com/sportsdataverse/sportsdataverse-data/releases) supply ESPN-derived NBA player boxes from 1993–94 and plays from 2002–03. ESPN supplies recent games, team ratings and standings. Check both the project's terms and the underlying data rights. The builders also use live pages; a Kaggle download alone is not sufficient.

Allow several GB of disk, substantial RAM for the parallel replay workers, and tens of minutes or longer for an initial build. Stop the app first. The following command **uses the network** and runs the producers in the table above, top to bottom, stopping on failure. It skips stages with all outputs present; a partially missing stage rebuilds that whole group. Back up any existing local data before mixing sources or rebuilding.

```sh
uv run python setup_data.py build
```

Check the log for failed seasons or source changes. If a builder fails after writing files, resolve the cause and rerun that producer explicitly; file presence does not certify a successful build. For example, to rebuild just the question tables, run `uv run python ask_data.py build`. It reuses versioned play-by-play tables and saves per-season leads when the combined `data/leads.parquet` is unavailable. A season is named by its **ending** year.

## Check and start

```sh
uv run python setup_data.py check
uv run python -c 'import ask; ask.S.load(); print("Newest NBA game:", ask.S.last_day)'
STAT_MOOSE_LIVE=1 ASK_NO_REFRESH=1 uv run uvicorn app:app --host 127.0.0.1 --port 8478
```

The first command checks core file presence, JSON structure and Parquet metadata, not the accuracy or coverage of each statistic. The second exercises the actual in-memory joins without starting the server. Restart after changing seed files. `ASK_NO_REFRESH=1` disables background updates, **not** live searches, comparisons or other on-demand calls. Those can contact ESPN, Basketball Reference, MLB, NHL, NBA and other news or sports sources depending on the query.

Only if permitted, omit `ASK_NO_REFRESH` to enable automatic updates (every 15 minutes, with player/game metadata about every six hours). A refresh can download missing seasons. For manual updates, run `uv run python ask_data.py refresh` with the server stopped. Refresh does not regenerate the historical seeds, awards archive or optional corrections.

## Optional coverage

Missing supplements reduce coverage. In particular, incomplete box scores can change career totals and rankings. Do not treat missing data as zero. The following commands use the network unless otherwise noted; the same access conditions apply.

- **Box-score corrections:** `uv run python ask_data.py gaps` after an initial box build produces `ask_gaps.parquet` for missing games and brief appearances. This can take hours. Then run `uv run python ask_data.py box` to merge it. For fully consistent replay tables, supply the corrections before the first replay build (`ask_data.py box`, then `ask_data.py gaps`, then `ask_data.py build`) or move the previous `cache/ask/pbp/` aside before rebuilding it.
- **Standings and filters:** `uv run python ask_data.py seeds` writes `cache/ask/seeds.json`. `uv run python ask_facts.py build` adds `who.parquet`, `bio.parquet`, `gameinfo.parquet` and roster logs under `cache/ask/`. For shooting hand, birthplace and high school, optionally supply `ask_bios.csv` with UTF-8 header `slug,hand,born,hs` before building facts. Use Basketball Reference player slugs, `L` or `R`, and quote place names containing commas. Missing rows do not trigger individual page downloads.
- **Other sports:** `uv run python sports_teams.py` builds `sports_teams.json.gz` for team aliases and historical matchup recognition. Without `sports_wnba.json.gz`, available ESPN season lines are used without WNBA archival corrections. An authorized operator can rebuild that archive with `uv run python audit_published.py wnba cache/audit`, then `archive` and `build` in place of `wnba`, keeping the same directory. This is a bulk audit, not a startup requirement.
- **Spelling:** `data/words.txt` is an optional whitespace-separated list of lowercase English words to protect from spelling correction. Without it, the parser uses its built-in vocabulary.
