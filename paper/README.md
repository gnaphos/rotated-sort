# Mutable Chunk Layouts for Time-Series Backfill

LaTeX sources, figures and data tables for the PVLDB paper, a standalone full version, and supplementary results.

## Build

From the repository root:

```sh
cd paper
latexmk -pdf -halt-on-error rotated-backfill.tex
latexmk -pdf -halt-on-error rotated-backfill-full.tex
latexmk -pdf -halt-on-error rotated-backfill-supplement.tex
```

Without `latexmk`, run the following from `paper/`:

```sh
pdflatex -halt-on-error rotated-backfill.tex
bibtex rotated-backfill
pdflatex -halt-on-error rotated-backfill.tex
pdflatex -halt-on-error rotated-backfill.tex
pdflatex -halt-on-error rotated-backfill-full.tex
bibtex rotated-backfill-full
pdflatex -halt-on-error rotated-backfill-full.tex
pdflatex -halt-on-error rotated-backfill-full.tex
pdflatex -halt-on-error rotated-backfill-supplement.tex
pdflatex -halt-on-error rotated-backfill-supplement.tex
```

The sources use pdfLaTeX and standard TeX Live or MiKTeX packages, including PGFPlots, pgfplotstable, algorithm and algpseudocode. The ACM class requires Libertine, Inconsolata and newtx fonts; the supplementary document also uses Latin Modern and longtable. Shell escape is not required.

The main PDF has 12 content pages, including acknowledgements, followed by one reference page. The full version has 26 pages and the supplementary PDF has eight. All three builds have no undefined references, overfull boxes or pending cross-reference warnings. Pagination can vary with TeX and package versions.

The full version shares the main scientific text and generated data. Its wrapper selects a single-column layout and includes the complete replay, diagnostic and Linux tables as regular numbered sections, together with the worked example and supporting sweeps. It omits the PVLDB publication block. Tables S1--S7 in the separate supporting PDF correspond to Tables 9--15 in the full version.

The PVLDB manuscript cites the [extended version hosted at UNSW](https://cgi.cse.unsw.edu.au/~wong/rotated-backfill-full.pdf). Its supporting references use that version's numbering: Table 9 for the synthetic sweep, Table 10 for recorded replays, Tables 11--13 for diagnostics, Section 4.1 for the worked example, and Sections 6.2--6.3 for the stress trials and arrival-share sweep. The artifact links point to the maintained [main branch](https://github.com/gnaphos/rotated-sort/tree/main). The recorded software revisions and measurement provenance remain in `PROVENANCE.json` and the benchmark manifests.

## Files

| Path | Contents |
|---|---|
| `rotated-backfill.tex` | Main manuscript in the PVLDB Volume 20 format |
| `rotated-backfill.pdf` | Compiled main manuscript |
| `rotated-backfill-full.tex` | Full-version wrapper using the shared manuscript sources |
| `rotated-backfill-full.pdf` | Standalone full paper with complete result tables |
| `rotated-backfill-supplement.tex` | Supplementary tables, figures and Linux results |
| `rotated-backfill-supplement.pdf` | Compiled supplementary document |
| `diagnostic-results.tex`, `diagnostic-appendix.tex` | Movement, allocation, memory and range-query diagnostics |
| `linux-results.tex`, `linux-appendix.tex` | Linux methods and result tables |
| `replay-appendix.tex` | Complete replay summaries |
| `chunk-worked-example.tex`, `allocation-supporting-results.tex` | Shared worked example and supporting sweeps |
| `references.bib` | Bibliography |
| `figures/` | Artwork, plot inputs and generated table data |
| `PROVENANCE.json` | Source revisions, data hashes and template provenance |

The unmodified template files are `acmart.cls`, `pvldb.sty` and `ACM-Reference-Format.bst`. Their source revision is recorded below and in `PROVENANCE.json`.

## Linux data and table generation

Linux scripts, inputs and measurements are in `benchmarks/redis_server/linux/`. The reported run is `results/run-20261216T063046Z-4w34nb6s/` within that directory.

From the repository root:

```sh
python3 paper/prepare_linux_data.py
python3 benchmarks/redis_server/linux/audit/check_results.py
```

The first command regenerates `paper/figures/linux-data.tex` from all 54 timing rows. The checker uses a separate Decimal calculation to recompute paired statistics from the raw CSVs. It prints a summary by default; `--help` describes the output and external-reference options. Checks requiring a separate source checkout, input reconstruction or original kit are reported as not performed when those references are not supplied.

Each case has six paired repeats of the same write trace. Seeds vary query windows and execution order. Reported gains are medians of within-trial throughput ratios. Mixed command rates include writes and range reads; `TS.INFO` values estimate per-series allocation. All trials are retained. Linux process RSS, movement diagnostics and allocation controls are outside this timing set.

The earlier `prepare_plot_data.py`, `prepare_replay_data.py`, `prepare_diagnostic_data.py` and drawing scripts use the existing research repository layout, including inputs under `benchmarks/redis_server/results/`. Generated figure and table files are included, so these scripts are not required to compile the documents.

The 13 Mac replay inputs are in `benchmarks/redis_server/results/`. A clean checkout of commit `620459c` on 24 December 2026 regenerated all five replay table definitions and four plot datasets byte for byte. The other plot, diagnostic and Linux data generators also reproduced their tracked outputs exactly. These checks use archived measurements; they do not rerun the timed experiments.

To repeat the data-generation checks from the repository root:

```sh
python3 paper/prepare_replay_data.py
python3 paper/prepare_plot_data.py
python3 paper/prepare_diagnostic_data.py
python3 paper/prepare_linux_data.py
git diff --exit-code -- paper/figures/replay-data.tex paper/figures/benchmark-plot-data.tex paper/figures/diagnostic-data.tex paper/figures/linux-data.tex
python3 benchmarks/redis_server/linux/audit/check_results.py
```

The default Linux audit passed 37 checks and matched all 927 numerical comparisons across 54 timing rows. Three comparisons requiring separately supplied sources, the original replay kit and independently obtained traces were not performed. The checked revision and scope are recorded in `PROVENANCE.json`.

## Source revisions

- [Research code and experimental data](https://github.com/gnaphos/rotated-sort/tree/main)
- [Official PVLDB template](https://github.com/vldbproceedings/VLDB-Template)
