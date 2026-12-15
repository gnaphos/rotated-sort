# Mutable Chunk Layouts for Time-Series Backfill: An Experimental Study

Build the manuscript from `paper/` with a LaTeX distribution that includes PGFPlots, `algorithm`, and `algpseudocode`.

```sh
latexmk -pdf -halt-on-error rotated-backfill.tex
```

The generated TeX tables ship with the source. To regenerate every table, place the CSV and JSON inputs from the complete experiment bundle in `benchmarks/redis_server/results/` and run the following commands with Python 3.10 or later.

```sh
python3 prepare_plot_data.py
python3 prepare_replay_data.py
python3 prepare_diagnostic_data.py
latexmk -pdf -halt-on-error rotated-backfill.tex
```

The [Redis benchmark guide](../benchmarks/redis_server/README.md) documents the server and module versions, input projections, source downloads, and command schedules. The [results directory](../benchmarks/redis_server/results/) includes the diagnostic trial CSVs. Run `python3 prepare_diagnostic_data.py` to regenerate the diagnostic tables from those results. The Ocean, Citi Bike and Tardis source links and projection commands in the guide reproduce the inputs used for those replays.
