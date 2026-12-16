#!/usr/bin/env python3
"""Portable, read-only audit of the bundled 54-row Linux replay results.

Default input: the recorded run in ../results, relative to this script.
Default output: a JSON summary on stdout; no files are created or overwritten.
Use --output NEW_FILE for the full audit, including every recalculated pair.

Statistics use Decimal arithmetic; the replay summarizer is neither imported
nor executed. Archive self-checksums establish
internal consistency only. External source/input/kit comparisons are explicitly
marked not checked unless their reference directories are supplied.
Python 3.9+; standard library only. Exit 0 means performed checks passed, 1 means
at least one completed check failed, and 2 means the audit could not complete.
"""
import argparse
import csv
from decimal import Decimal, getcontext
import hashlib
import json
import math
from pathlib import Path
import sys


def audit_results(result_directory, benchmark_source=None, independent_inputs=None, delivered_kit=None):
    getcontext().prec = 40
    D = Decimal
    ROOT = result_directory
    UPSTREAM = benchmark_source
    KNOWN = independent_inputs
    KIT = delivered_kit
    SEEDS = [91, 271, 991, 2311, 5783, 7481]
    LAYOUTS = ['packed-batched', 'rotated-batched', 'slotted-batched']
    CASES = [('ocean-ii', 0), ('citi-bike', 0), ('citi-bike', 10)]
    FIELDS = ['late_lag_p50', 'late_lag_p95', 'max_late_run', 'actual_late_pct', 'commands_per_second',
              'add_server_us', 'range_server_us', 'add_p99_us', 'range_p99_us', 'series_bytes',
              'server_us_per_write_including_reads', 'chunks_per_series', 'buffer_growths', 'chunk_splits']
    manifest = json.loads((ROOT / 'run-manifest.json').read_text(encoding="utf-8"))
    supplied = json.loads((ROOT / 'linux-summary.json').read_text(encoding="utf-8"))
    checks, comparisons = [], []


    def check(name, passed, detail=None):
        result = {'check': name, 'pass': None if passed is None else bool(passed),
                  'status': 'not_checked' if passed is None else ('pass' if passed else 'fail')}
        if detail is not None:
            result['detail'] = detail
        checks.append(result)


    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()


    def median(values):
        values = sorted(values)
        n = len(values)
        return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / D(2)


    def quantile(values, p):
        values = sorted(values)
        position = D(len(values) - 1) * p
        lo = int(position)
        fraction = position - lo
        return values[lo] if not fraction else values[lo] * (1 - fraction) + values[lo + 1] * fraction


    def distribution(values):
        return {'median': median(values), 'q1': quantile(values, D('.25')), 'q3': quantile(values, D('.75')),
                'min': min(values), 'max': max(values), 'values': values}


    def compare(label, expected, actual):
        if isinstance(expected, (int, float, D)) and not isinstance(expected, bool):
            passed = math.isclose(float(expected), float(actual), rel_tol=1e-12, abs_tol=1e-9)
            delta = float(expected) - float(actual)
        else:
            passed, delta = expected == actual, None
        comparisons.append({'field': label, 'pass': passed, 'difference': delta})


    def read(name, dataset):
        with (ROOT / name).open(newline='', encoding='utf-8') as stream:
            rows = list(csv.DictReader(stream))
        for line, row in enumerate(rows, 2):
            row['dataset'] = dataset
            row['source_file'] = name
            row['source_line'] = line
            for field in ('trial', 'seed', 'range_every', 'chunk_kib'):
                row[field] = int(row[field])
            for field in FIELDS:
                row[field] = D(row[field])
        return rows


    raw = read('ocean-ii-linux-trials.csv', 'ocean-ii') + read('citibike-linux-trials.csv', 'citi-bike')
    indexed = {(r['dataset'], r['range_every'], r['layout'], r['trial']): r for r in raw}
    expected_keys = {(name, every, layout, trial) for name, every in CASES for layout in LAYOUTS for trial in range(1, 7)}
    check('exact_54_unique_expected_rows', len(raw) == 54 and len(indexed) == 54 and set(indexed) == expected_keys)
    check('exact_trial_seed_pairs', all(r['seed'] == SEEDS[r['trial'] - 1] for r in raw))
    check('expected_case_labels', all(r['chunk_kib'] == 256 and r['late_pct'] == 'observed'
                                    and r['pattern'] == 'trace-event-ascending' and r['lag_band'] == 'observed' for r in raw))
    check('finite_nonnegative_raw_metrics', all(r[f].is_finite() and r[f] >= 0 for r in raw for f in FIELDS))
    check('positive_rate_and_total_cost', all(r['commands_per_second'] > 0 and r['server_us_per_write_including_reads'] > 0 for r in raw))
    check('write_only_range_zeros', all(not r['range_server_us'] and not r['range_p99_us'] for r in raw if not r['range_every']))

    file_hashes = []
    for name, expected in manifest['result_file_sha256'].items():
        actual = sha(ROOT / name)
        file_hashes.append({'file': name, 'sha256': actual, 'matches_manifest': actual == expected})
    check('all_manifest_file_hashes', all(x['matches_manifest'] for x in file_hashes), {'checked_files': len(file_hashes)})
    sha_lines = []
    for line in (ROOT / 'SHA256SUMS').read_text(encoding="utf-8").splitlines():
        expected, name = line.split('  ', 1)
        sha_lines.append({'file': name, 'matches': sha(ROOT / name) == expected})
    check('all_SHA256SUMS_entries', all(x['matches'] for x in sha_lines), {'checked_files': len(sha_lines)})
    if UPSTREAM is None:
        check('external_benchmark_source_hashes', None,
              '--benchmark-source was not supplied; source hashes recorded in the archive are not an independent source comparison.')
    else:
        check('external_benchmark_source_hashes', all(sha(UPSTREAM / name) == expected
              for name, expected in manifest['benchmark_source_sha256'].items()),
              {'checked_files': len(manifest['benchmark_source_sha256']), 'reference_directory': UPSTREAM.name})
    provenance_names = ['README.md', 'capture_environment.py', 'inputs.lock.json', 'run_linux_replays.py', 'summarize_linux_results.py']
    # Recorded hashes identify the executed kit. A prose-only README revision
    # has a separate distribution hash; executable snapshots stay unchanged.
    documentation_updates = manifest.get('documentation_updates', {})
    if set(documentation_updates) - {'provenance/README.md'}:
        raise ValueError('Only the archived README may have a documentation update.')
    packaged_kit_hashes = dict(manifest['kit_sha256'])
    for name, change in documentation_updates.items():
        if change['original_sha256'] != manifest['kit_sha256']['README.md']:
            raise ValueError('The README update does not match its recorded hash.')
        packaged_kit_hashes['README.md'] = change['sha256']
    check('packaged_kit_hashes_match_manifest', all(sha(ROOT / 'provenance' / name) == packaged_kit_hashes[name] for name in provenance_names))
    if KIT is None:
        check('external_delivered_kit_hashes', None,
              '--delivered-kit was not supplied; copied kit files are checked against archive records only.')
    else:
        check('external_delivered_kit_hashes',
              all(manifest['kit_sha256'][name] == sha(KIT / name) for name in provenance_names),
              {'checked_files': len(provenance_names), 'reference_directory': KIT.name,
               'scope': 'Recorded kit hashes, before any documented README revision.'})
    lock = json.loads((ROOT / 'provenance/inputs.lock.json').read_text(encoding="utf-8"))
    trace_checks = []
    for item in lock['inputs']:
        projection = item['projection']
        path = ROOT / 'inputs' / projection['file']
        with path.open(newline='', encoding='utf-8') as stream:
            observed_count = sum(1 for _ in csv.DictReader(stream))
        trace_checks.append({'dataset': item['dataset'], 'file': projection['file'], 'sha256': sha(path),
                             'matches_lock': sha(path) == projection['sha256'],
                             'matches_external_input_trace': None if KNOWN is None else sha(path) == sha(KNOWN / projection['file']),
                             'rows': observed_count, 'bytes': path.stat().st_size})
    check('locked_projected_input_traces', all(x['matches_lock'] and x['rows'] == 65536 for x in trace_checks),
          'Internal consistency of the projected files with the lock file included in this archive.')
    if KNOWN is None:
        check('external_input_trace_hashes', None,
              '--independent-inputs was not supplied; matching the archived input lock does not establish an independent reconstruction.')
    else:
        check('external_input_trace_hashes', all(x['matches_external_input_trace'] for x in trace_checks),
              {'checked_files': len(trace_checks), 'reference_directory': KNOWN.name})

    build = json.loads((ROOT / 'provenance/build-manifest.json').read_text(encoding="utf-8"))
    verification = json.loads((ROOT / 'provenance/verification.json').read_text(encoding="utf-8"))
    environments = {phase: json.loads((ROOT / f'environment-{phase}.json').read_text(encoding="utf-8")) for phase in ('before', 'after')}
    binary_records = []
    for path, expected in manifest['validated_binary_sha256'].items():
        values = [build['sha256'][path]] + [environments[phase]['artifacts'][path]['sha256'] for phase in ('before', 'after')]
        if path != 'redis-core/src/redis-server':
            vrow = next(r for r in verification['checks'] if
                        (path == 'timeseries-stock.so' and r['build'] == 'stock') or
                        (path != 'timeseries-stock.so' and r.get('layout') == Path(path).stem.removeprefix('timeseries-replay-')))
            values.append(vrow['module_sha256'])
        binary_records.append({'path': path, 'sha256': expected, 'records_agree': all(v == expected for v in values)})
    check('binary_hash_records_consistent', all(x['records_agree'] for x in binary_records),
          'Checks records in build, verification, and before/after snapshots; executable binaries are not included in the returned archive.')
    check('four_passed_verification_records', verification['status'] == 'pass' and len(verification['checks']) == 4
          and all(r['status'] == 'pass' for r in verification['checks']))
    check('complete_success_manifest', manifest['status'] == 'complete' and manifest['exit_code'] == 0)
    arguments = []
    for invocation in manifest['timing_invocations']:
        name, args = invocation['dataset'], invocation['arguments']
        pos = 2
        options = {}
        while pos < len(args):
            key = args[pos]
            pos += 1
            values = []
            while pos < len(args) and not args[pos].startswith('--'):
                values.append(args[pos])
                pos += 1
            options[key] = values
        expected = {'--trace-prefill': ['32758' if name == 'ocean-ii' else '32768'],
                    '--receipt-ties': ['event-ascending'], '--trace-range-ms': ['120000'], '--chunks': ['256'],
                    '--range-every': ['0'] if name == 'ocean-ii' else ['0', '10'], '--trials': ['6'], '--layouts': LAYOUTS}
        matches = all(options.get(key) == value for key, value in expected.items())
        expected_trace = 'g1135-trace.csv' if name == 'ocean-ii' else 'citibike-trace.csv'
        matches = matches and Path(options['--trace'][0]).name == expected_trace
        arguments.append({'dataset': name, 'matches_protocol': matches, 'options': options,
                          'completed': invocation['status'] == 'completed'})
    check('recorded_invocations_match_exact_protocol', len(arguments) == 2 and all(x['matches_protocol'] and x['completed'] for x in arguments))

    cases = []
    for dataset, every in CASES:
        writes = 65556 if dataset == 'ocean-ii' else 65536
        reads = 6554 if every else 0
        expected_late = D(100) * D(32033 if dataset == 'ocean-ii' else 25680) / D(writes / 2)
        rows = [indexed[dataset, every, layout, trial] for layout in LAYOUTS for trial in range(1, 7)]
        check(f'{dataset}/{every}:late_fraction', all(abs(r['actual_late_pct'] - expected_late) < D('1e-10') for r in rows))
        supplied_case = next(c for c in supplied['cases'] if c['dataset'] == dataset and c['range_every'] == every)
        result = {'dataset': dataset, 'range_every': every, 'writes': writes, 'ranges': reads, 'layouts': [], 'comparisons': []}
        for layout in LAYOUTS:
            group = [indexed[dataset, every, layout, trial] for trial in range(1, 7)]
            stats = {field: distribution([r[field] for r in group]) for field in FIELDS}
            stats['end_to_end_writes_per_second'] = distribution([r['commands_per_second'] * writes / (writes + reads) for r in group])
            durations = [D(writes + reads) / r['commands_per_second'] for r in group]
            medians = {field: stat['median'] for field, stat in stats.items()}
            submitted = next(s for s in supplied_case['layout_summaries'] if s['layout'] == layout)
            for field, value in medians.items():
                compare(f'{dataset}/{every}/{layout}/median/{field}', value, submitted['medians'][field])
            # The exact combined cost is not reconstructed from rounded component means.
            precision_checks = []
            for r in group:
                reconstructed = r['add_server_us'] + D(reads) / writes * r['range_server_us']
                bound = D('.005') * (1 + D(reads) / writes) + D('.000001')
                precision_checks.append(abs(reconstructed - r['server_us_per_write_including_reads']) <= bound)
            check(f'{dataset}/{every}/{layout}:component_rounding_consistent', all(precision_checks))
            invariants = {field: sorted(set(r[field] for r in group)) for field in
                          ('series_bytes', 'chunks_per_series', 'buffer_growths', 'chunk_splits')}
            check(f'{dataset}/{every}/{layout}:fixed_structural_counts', all(len(values) == 1 for values in invariants.values()))
            result['layouts'].append({'layout': layout, 'statistics': stats, 'inferred_timed_elapsed_seconds': durations,
                                      'structural_values': invariants})
        for candidate, baseline in [('rotated-batched', 'packed-batched'), ('slotted-batched', 'packed-batched'), ('slotted-batched', 'rotated-batched')]:
            sub_pair = next(p for p in supplied_case['comparisons'] if p['candidate'] == candidate and p['baseline'] == baseline)
            pair = {'candidate': candidate, 'baseline': baseline}
            for label, field, inverse in [('end_to_end', 'commands_per_second', False),
                                           ('server_execution', 'server_us_per_write_including_reads', True)]:
                points = []
                for trial in range(1, 7):
                    a, b = indexed[dataset, every, candidate, trial][field], indexed[dataset, every, baseline, trial][field]
                    ratio = b / a if inverse else a / b
                    points.append({'trial': trial, 'seed': SEEDS[trial - 1], 'candidate': a, 'baseline': b,
                                   'speed_ratio': ratio, 'gain_percent': (ratio - 1) * 100})
                gains = [point['gain_percent'] for point in points]
                stats = distribution(gains)
                computed = {'median_gain_percent': stats['median'], 'q1_gain_percent': stats['q1'], 'q3_gain_percent': stats['q3'],
                            'minimum_gain_percent': stats['min'], 'maximum_gain_percent': stats['max'],
                            'wins': sum(g > 0 for g in gains), 'ties': sum(g == 0 for g in gains), 'losses': sum(g < 0 for g in gains)}
                for key, expected in computed.items():
                    compare(f'{dataset}/{every}/{candidate}/{baseline}/{label}/{key}', expected, sub_pair[label][key])
                for index, point in enumerate(points):
                    for key, value in point.items():
                        compare(f'{dataset}/{every}/{candidate}/{baseline}/{label}/trial{index + 1}/{key}', value, sub_pair[label]['pairs'][index][key])
                pair[label] = {**computed, 'pairs': points,
                               'leave_one_trial_out_medians': [{'omitted_trial': trial + 1,
                                                                'median_gain_percent': median(gains[:trial] + gains[trial + 1:])}
                                                               for trial in range(6)]}
            result['comparisons'].append(pair)
        cases.append(result)
    check('all_supplied_summary_numeric_fields_match_independent_calculation', all(c['pass'] for c in comparisons),
          {'numeric_comparisons': len(comparisons), 'mismatches': [c for c in comparisons if not c['pass']]})

    # Independently reconstruct all numerical table rows in Markdown.
    expected_md = []
    for case in cases:
        label = ('Ocean II' if case['dataset'] == 'ocean-ii' else 'Citi Bike') + (' writes' if not case['range_every'] else ' mixed (R10)')
        for layout in case['layouts']:
            m = {field: float(s['median']) for field, s in layout['statistics'].items()}
            range_text = '—' if not case['range_every'] else f"{m['range_server_us']:.3f}"
            expected_md.append(f"| {label} | {layout['layout'].split('-')[0].title()} | {m['commands_per_second']/1000:.1f} | {m['end_to_end_writes_per_second']/1000:.1f} | {m['server_us_per_write_including_reads']:.3f} | {m['add_server_us']:.3f} | {range_text} | {m['series_bytes']/1024:.1f} |")
        for pair in case['comparisons']:
            e = {k: float(v) for k, v in pair['end_to_end'].items() if not isinstance(v, list)}
            s = pair['server_execution']
            a, b = pair['candidate'].split('-')[0].title(), pair['baseline'].split('-')[0].title()
            expected_md.append(f"| {label} | {a} / {b} | {e['median_gain_percent']:+.1f}% | {e['q1_gain_percent']:+.1f}% to {e['q3_gain_percent']:+.1f}% | {e['minimum_gain_percent']:+.1f}% to {e['maximum_gain_percent']:+.1f}% | {int(e['wins'])} / {int(e['ties'])} / {int(e['losses'])} | {float(s['median_gain_percent']):+.1f}% |")
        expected_md.append(f"| {label} | {case['writes']:,} | {case['ranges']:,} | {case['writes'] + case['ranges']:,} |")
    actual_md = (ROOT / 'linux-summary.md').read_text(encoding="utf-8")
    check('all_Markdown_numerical_rows_match', all(line in actual_md for line in expected_md), {'checked_rows': len(expected_md)})

    outlier_records = []
    for dataset, every, trial in [('ocean-ii', 0, 2), ('citi-bike', 0, 5), ('citi-bike', 10, 5)]:
        target = indexed[dataset, every, 'slotted-batched', trial]
        peers = [indexed[dataset, every, 'slotted-batched', t] for t in range(1, 7) if t != trial]
        record = {'dataset': dataset, 'range_every': every, 'trial': trial, 'seed': target['seed'],
                  'source_file': target['source_file'], 'source_line': target['source_line'],
                  'metrics': {field: target[field] for field in FIELDS},
                  'other_five_trials': {field: distribution([r[field] for r in peers]) for field in
                                       ('commands_per_second', 'add_server_us', 'range_server_us', 'server_us_per_write_including_reads')}}
        outlier_records.append(record)

    audit = {'input_directory': '../results/' + ROOT.name, 'method': 'Separate Decimal calculation from raw CSVs; explicit median and inclusive linear interpolation; replay summarizer not imported or executed',
             'raw_row_count': len(raw), 'all_performed_checks_pass': all(c['pass'] is not False for c in checks), 'checks': checks,
             'file_hash_checks': file_hashes, 'SHA256SUMS_checks': sha_lines, 'trace_checks': trace_checks,
             'binary_hash_record_checks': binary_records, 'recorded_arguments': arguments,
             'summary_numeric_comparisons': len(comparisons), 'summary_numeric_mismatches': [c for c in comparisons if not c['pass']],
             'cases': cases, 'outliers': outlier_records,
             'interpretation_limits': ['All six trials are retained; leave-one-out values are sensitivity diagnostics, not replacement results.',
                                       'Six repeats use the same recorded write trace; query windows vary by seed in the mixed case.',
                                       'TS.INFO series_bytes are allocation estimates, not process RSS.',
                                       'No Linux fixed-scratch/range-phase controls or relocation counters were run in this timing package.',
                                       'The six per-layout process repeats are one execution block on one Linux machine.'],
             'scope_note': 'This portable checker recalculates statistics and checks archive consistency. Interpretation is separate from verification; external comparisons are performed only when explicitly supplied.'}
    failed = [c for c in checks if c['pass'] is False]
    not_checked = [c for c in checks if c['pass'] is None]
    audit['status'] = ('failed' if failed else
                       'passed_with_external_checks_not_performed' if not_checked else 'passed')
    audit['all_checks_pass'] = False if failed else None if not_checked else True
    audit['check_counts'] = {'passed': sum(c['pass'] is True for c in checks),
                             'failed': len(failed), 'not_checked': len(not_checked), 'total': len(checks)}
    audit['provenance_scope'] = {
        'internal_checks': 'Checksums recorded in the same archive establish internal consistency, not independently authenticated origin.',
        'external_reference_directories': {
            'benchmark_source': None if UPSTREAM is None else UPSTREAM.name,
            'independent_inputs': None if KNOWN is None else KNOWN.name,
            'delivered_kit': None if KIT is None else KIT.name},
        'external_reference_note': 'Explicit external references are compared by content. The auditor must establish their independent provenance separately.'}
    return audit


def brief_summary(audit):
    return {
        'status': audit['status'],
        'input_directory': audit['input_directory'],
        'raw_row_count': audit['raw_row_count'],
        'check_counts': audit['check_counts'],
        'all_performed_checks_pass': audit['all_performed_checks_pass'],
        'all_checks_pass': audit['all_checks_pass'],
        'summary_numeric_comparisons': audit['summary_numeric_comparisons'],
        'summary_numeric_mismatches': len(audit['summary_numeric_mismatches']),
        'failed_checks': [c for c in audit['checks'] if c['pass'] is False],
        'not_checked': [c for c in audit['checks'] if c['pass'] is None],
        'provenance_scope': audit['provenance_scope'],
        'case_medians': [
            {'dataset': case['dataset'], 'range_every': case['range_every'],
             'gains': [
                 {'candidate': pair['candidate'], 'baseline': pair['baseline'],
                  'median_end_to_end_gain_percent': float(pair['end_to_end']['median_gain_percent'])}
                 for pair in case['comparisons']]}
            for case in audit['cases']]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results-dir', '--results', type=Path,
                        default=Path(__file__).resolve().parent.parent / 'results' / 'run-20261216T063046Z-4w34nb6s',
                        help='result directory (default: recorded run under ../results)')
    parser.add_argument('--output', '--json-out', type=Path,
                        help='create a NEW full-audit JSON file; an existing path is never overwritten')
    parser.add_argument('--benchmark-source', type=Path,
                        help='external directory containing the pinned benchmark Python scripts')
    parser.add_argument('--independent-inputs', type=Path,
                        help='external directory containing independently obtained/projected trace CSVs')
    parser.add_argument('--delivered-kit', type=Path,
                        help='external copy of the originally delivered replay kit')
    args = parser.parse_args(argv)
    try:
        root = args.results_dir.expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('The results directory is not a directory.')
        references = {}
        for name in ('benchmark_source', 'independent_inputs', 'delivered_kit'):
            value = getattr(args, name)
            if value is not None:
                value = value.expanduser().resolve(strict=True)
                if not value.is_dir():
                    raise ValueError(f'--{name.replace("_", "-")} must be a directory.')
                if value.is_relative_to(root):
                    raise ValueError(f'--{name.replace("_", "-")} must reference files outside the audited archive; archived copies are not an independent comparison.')
            references[name] = value
        if args.output is not None and args.output.expanduser().exists():
            raise FileExistsError(f'Refusing to overwrite existing output: {args.output}')
        audit = audit_results(root, **references)
        if args.output is not None:
            serialized = json.dumps(audit, indent=2,
                                    default=lambda value: float(value) if isinstance(value, Decimal) else str(value),
                                    allow_nan=False) + '\n'
            with args.output.expanduser().open('x', encoding='utf-8') as destination:
                destination.write(serialized)
        print(json.dumps(brief_summary(audit), indent=2, allow_nan=False))
        return 0 if audit['all_performed_checks_pass'] else 1
    except (OSError, ValueError, KeyError, IndexError, StopIteration, ArithmeticError, csv.Error) as exc:
        print(f'Audit could not complete: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
