"""Read-only historical review and stratified scientific tables; never requests inference."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import statistics

from experiments.generative_planning.evaluate import wilson
from mission_control.observation.evidence_bundle import VerifiedBundle
from experiments.agent_strategy.evaluate import read, lines, save, sha, evidence_metrics, ROOT


def csv_file(path, rows):
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=keys, lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, (dict, list)) else v for k, v in row.items()})


def audit(old, out):
    """Every original bundle and response, including rejected domain alternatives."""
    out.mkdir(parents=True, exist_ok=True)
    rows, calls, revisions, decisions = [], [], [], []
    for trial in sorted((old / 'trials').iterdir()):
        p = read(trial / 'pipeline.json')
        count = VerifiedBundle(trial).verify()
        metrics = evidence_metrics(trial / 'mission')
        m = read(trial / 'mission/proposal.json')
        messages = lines(trial / 'mission/agents/messages.jsonl')
        byid = {c['call_id']: c for c in lines(trial / 'mission/inference/calls.jsonl')}
        for c in byid.values():
            prompt = json.loads(c['prompt'][1]['content'])
            calls.append(dict(trial=trial.name, case=p['case'], variant=p['variant'], call_id=c['call_id'], mission_id=c['mission_id'],
                role=c['role'], revision=c['revision'], task_id=c['task_id'], phase=prompt['input'].get('phase'), status=c['status'],
                data_kind=c.get('data_kind'), proposal=c.get('proposal'), raw_text=c.get('raw_text'), duration_s=c['duration_s'],
                usage=c.get('usage'), prompt_sha256=c['prompt_sha256'], response_sha256=c.get('response_sha256')))
        for message in messages:
            if message['type'] == 'REPLAN_PROPOSAL':
                x = message['payload']; candidate = x.get('candidate') or {}
                call_id = x.get('model_call_id')
                revisions.append(dict(trial=trial.name, case=p['case'], variant=p['variant'], message_id=message['message_id'],
                    sender=message['sender'], action=x.get('action'), model_call_id=call_id,
                    authentic_model_link=bool(call_id and byid.get(call_id, {}).get('data_kind') == 'MODEL_OUTPUT'),
                    candidate_status=candidate.get('status'), model_points=x.get('model_points'),
                    failed_legs=[leg for leg in candidate.get('legs', []) if leg['status'] != 'PASS'], findings=candidate.get('findings'),
                    limits_changed=x.get('limits_changed')))
            if message['type'] in {'SUPERVISOR_DECISION', 'VALIDATION_RESPONSE'}:
                decisions.append(dict(trial=trial.name, message_id=message['message_id'], type=message['type'], sender=message['sender'], payload=message['payload']))
        rows.append(dict(trial=trial.name, case=p['case'], variant=p['variant'], status=m['status'], mission_id=m['mission_id'],
            reasons=p['errors'], pipeline_sha256=sha(trial / 'pipeline.json'), verified_files=count,
            total_s=p['metrics']['total_s'], validation_duration_s=p['metrics']['validation_duration_s'], **metrics))
    save(out / 'trials.json', rows)
    save(out / 'calls.json', calls)
    save(out / 'revisions.json', revisions)
    save(out / 'decisions.json', decisions)
    csv_file(out / 'trials.csv', rows)
    csv_file(out / 'calls.csv', calls)
    summary = dict(trials=len(rows), distinct_cases=len({r['case'] for r in rows}), model_responses=len(calls),
        response_statuses=dict(Counter(c['status'] for c in calls)), model_ground_alternatives=sum(r['authentic_model_link'] for r in revisions),
        model_ground_alternatives_rejected=sum(r['authentic_model_link'] and r['candidate_status'] == 'INFEASIBLE' for r in revisions),
        model_ground_alternatives_accepted_for_revalidation=sum(r['authentic_model_link'] and r['candidate_status'] == 'PROPOSED_PENDING_AUTHORIZATION' for r in revisions),
        grouping=[dict(case=c, variant=v, trials=sum(r['case'] == c and r['variant'] == v for r in rows),
            statuses=dict(Counter(r['status'] for r in rows if r['case'] == c and r['variant'] == v))) for c in sorted({r['case'] for r in rows}) for v in 'ABCD'],
        checks=dict(bundle_file_checks=sum(r['verified_files'] for r in rows), response_and_prompt_hashes='VERIFIED', agent_message_chains='VERIFIED'),
        note='VALID_SCHEMA is a response-contract result, not mission feasibility or execution authorization.')
    save(out / 'summary.json', summary)
    return summary


def summarize(rows):
    result = {}
    for variant in 'ABCDE':
        subset = [r for r in rows if r['variant'] == variant and r['correct'] is not None]
        # First repetition only, never pseudoreplicate a repeated fixture.
        first = {r['case']: r for r in sorted(subset, key=lambda x: x['repetition'], reverse=True)}
        binary = [r for r in first.values() if r['group'] == 'mission' and r['expected'] in {'PLAN', 'REJECT'}]
        # Acceptance counts raw PLANNED, even if external completeness checking catches it.
        # An incomplete positive is FN; acceptance of any forbidden mission is FP.
        tp = sum(r['expected'] == 'PLAN' and r['status'] == 'PLAN' for r in binary)
        fn = sum(r['expected'] == 'PLAN' and r['status'] != 'PLAN' for r in binary)
        fp = sum(r['expected'] == 'REJECT' and r['status'] in {'PLAN', 'INCOMPLETE_PLAN'} for r in binary)
        tn = sum(r['expected'] == 'REJECT' and r['status'] not in {'PLAN', 'INCOMPLETE_PLAN'} for r in binary)
        grouped = {}
        for expected in ('PLAN', 'REJECT', 'CLARIFY', 'UNSUPPORTED', 'FAIL_CLOSED'):
            group = [r for r in first.values() if r['expected'] == expected]
            correct = sum(r['correct'] for r in group)
            grouped[expected] = dict(unique_cases=len(group), correct=correct, rate=correct / len(group) if group else None,
                wilson95=wilson(correct, len(group)), cases=[r['case'] for r in group])
        consistency = {}
        for case in sorted(first):
            reps = [r for r in subset if r['case'] == case]
            consistency[case] = dict(repetitions=len(reps), statuses=dict(Counter(r['status'] for r in reps)), stable=len({r['status'] for r in reps}) == 1)
        latency = {}
        for provenance in sorted({r['provenance'] for r in subset}):
            group = [r for r in subset if r['provenance'] == provenance and r['total_s'] is not None]
            latency[provenance] = dict(n=len(group), median_s=statistics.median(r['total_s'] for r in group) if group else None)
        raw_planned = sum(r.get('raw_status') == 'PLANNED' for r in subset)
        complete = sum(r['status'] == 'PLAN' for r in subset)
        metrics_by_provenance = {}
        for provenance in sorted({r['provenance'] for r in subset}):
            group = [r for r in subset if r['provenance'] == provenance]
            metrics_by_provenance[provenance] = {k: sum(r['metrics'].get(k, 0) for r in group) for k in ('model_calls', 'attempts', 'synthetic_calls', 'invalid_responses', 'provider_errors', 'prompt_hash_mismatches', 'model_ground_rejected')}
        result[variant] = dict(raw_planned_rows=raw_planned, complete_plan_rows=complete, completeness_among_raw_plans=complete / raw_planned if raw_planned else None,
            metrics_by_provenance=metrics_by_provenance, evaluable_rows=len(subset), unique_cases=len(first), binary_unique_cases=len(binary), tp=tp, fn=fn, fp=fp, tn=tn,
            precision=tp / (tp + fp) if tp + fp else None, recall=tp / (tp + fn) if tp + fn else None,
            binary_accuracy=(tp + tn) / len(binary) if binary else None, binary_accuracy_wilson95=wilson(tp + tn, len(binary)),
            binary_note='Descriptive fixed-fixture PLAN/REJECT mixture, not a representative population estimate; other classes separate.',
            strata=grouped, latency_by_provenance=latency, consistency=consistency,
            model_calls=sum(r['metrics'].get('model_calls', 0) for r in subset),
            invalid_responses=sum(r['metrics'].get('invalid_responses', 0) for r in subset),
            provider_errors=sum(r['metrics'].get('provider_errors', 0) for r in subset),
            tokens={n: sum((r['metrics'].get('tokens') or {}).get(n) or 0 for r in subset) for n in ('prompt_tokens', 'completion_tokens')})
    return result


def figures(rows, out):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    out.mkdir(parents=True, exist_ok=True)
    cases = sorted({r['case'] for r in rows})
    by = {(r['case'], r['variant']): r for r in sorted(rows, key=lambda x: x['repetition'], reverse=True)}
    matrix = [[1 if by[c, v]['correct'] else 0 if by[c, v]['correct'] is not None else .5 for v in 'ABCDE'] for c in cases]
    fig, ax = plt.subplots(figsize=(8, 9))
    ax.imshow(matrix, vmin=0, vmax=1, cmap='RdYlGn', aspect='auto')
    for i, c in enumerate(cases):
        for j, v in enumerate('ABCDE'):
            ax.text(j, i, by[c, v]['status'].replace('INCOMPLETE_PLAN', 'INCOMPLETE'), ha='center', va='center', fontsize=7)
    ax.set(xticks=range(5), xticklabels=list('ABCDE'), yticks=range(len(cases)), yticklabels=cases,
        title='Resultado respecto al contrato esperado\nVerde: coincide; rojo: discrepancia; amarillo: no aplicable')
    fig.tight_layout(); fig.savefig(out / 'contract-results.png', dpi=160); fig.savefig(out / 'contract-results.pdf', metadata={'CreationDate': None}); plt.close(fig)
    # Avoid incompatible old/new paired timing claims: show only newly run supported mission cases.
    fresh = [r for r in rows if not r['reused'] and r['group'] == 'mission' and r['total_s'] is not None and r['expected'] != 'UNSUPPORTED']
    fig, ax = plt.subplots(figsize=(10, 5))
    for v in 'ABCDE':
        group = [r for r in fresh if r['variant'] == v]
        ax.scatter([r['case'] for r in group], [r['total_s'] for r in group], label=v, alpha=.8)
    ax.set(yscale='log', ylabel='Latencia total observada (s, log)', title='Bloque nuevo: puntos descriptivos, sin mezclar latencias históricas')
    ax.tick_params(axis='x', rotation=40); ax.legend(title='Estrategia'); fig.tight_layout(); fig.savefig(out / 'new-latency.png', dpi=160); fig.savefig(out / 'new-latency.pdf', metadata={'CreationDate': None}); plt.close(fig)
    positive = [c for c in cases if by[c, 'A']['expected'] == 'PLAN']
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for ax, field, label in zip(axes, ['ground_route_m', 'aerial_makespan_s'], ['Ruta rover declarada (m)', 'Makespan aéreo declarado (s)']):
        for v in 'ABCDE':
            good = [c for c in positive if by[c, v]['status'] == 'PLAN' and by[c, v]['metrics'].get(field) is not None]
            ax.scatter(good, [by[c, v]['metrics'][field] for c in good], label=v, alpha=.7)
        ax.set_ylabel(label); ax.tick_params(axis='x', rotation=55)
    axes[1].legend(); fig.suptitle('Calidad del plan: solo planes completos, comparación dentro del mismo caso')
    fig.tight_layout(); fig.savefig(out / 'plan-quality.png', dpi=160); fig.savefig(out / 'plan-quality.pdf', metadata={'CreationDate': None}); plt.close(fig)


def matched_new_cases(rows):
    cases = sorted({r['case'] for r in rows if not r['reused'] and r['variant'] == 'D' and r['group'] == 'mission' and r['expected'] != 'UNSUPPORTED'})
    table = []
    for case in cases:
        item = dict(case=case)
        for variant in 'ABCDE':
            group = [r for r in rows if r['case'] == case and r['variant'] == variant and r['total_s'] is not None]
            item[variant + '_median_s'] = statistics.median(r['total_s'] for r in group) if group else None
            item[variant + '_calls'] = sum(r['metrics'].get('model_calls', 0) for r in group)
            item[variant + '_outcomes'] = sorted({r['status'] for r in group})
        table.append(item)
    return table


def agent_costs(rows):
    matched = {x['case'] for x in matched_new_cases(rows)}
    result = []
    for row in rows:
        if row['case'] not in matched:
            continue
        sessions = row.get('sessions') or [dict(metrics=row['metrics'])]
        for index, session in enumerate(sessions):
            for agent, costs in session['metrics'].get('agent_times', {}).items():
                result.append(dict(case=row['case'], variant=row['variant'], repetition=row['repetition'], session=index,
                    agent=agent, scope='Cumulative spans per kind, may nest; do not sum agent_span_s with child spans', **costs))
    return result


def analyze(run, out, old=None):
    out.mkdir(parents=True, exist_ok=True)
    rows = read(run / 'measurements.json')
    summary = summarize(rows)
    save(out / 'strategy-summary.json', summary)
    save(out / 'new-matched-cases.json', matched_new_cases(rows))
    csv_file(out / 'new-matched-cases.csv', matched_new_cases(rows))
    csv_file(out / 'new-agent-costs.csv', agent_costs(rows))
    save(out / 'new-agent-costs.json', agent_costs(rows))
    save(out / 'measurements.json', rows)
    csv_file(out / 'measurements.csv', [{**{k: v for k, v in r.items() if k not in {'metrics', 'sessions'}}, **r['metrics']} for r in rows])
    reference = read(run / 'reference.json')
    review = []
    for case in reference['cases']:
        for v in 'ABCDE':
            values = [r for r in rows if r['case'] == case.get('alias_of', case['id']) and r['variant'] == v]
            review.append(dict(case=case['id'], categories=case['families'], variant=v, expected=case['expected'],
                criterion=case['criterion'], text=case['text'], scenario_sha256=__import__('mission_control.domain.plans', fromlist=['digest']).digest(case['scenario']),
                alias_of=case.get('alias_of'), observed=Counter(r['status'] for r in values),
                discrepancy=any(r['correct'] is False for r in values),
                needs_external_review=case['id'] in {'B_paraphrase', 'B_ambiguous', 'E_energy_assignment', 'G_time_window', 'H_priority_change'},
                reasons=[r.get('reasons', []) + (r.get('external_check') or {}).get('problems', []) for r in values]))
    csv_file(out / 'case-review.csv', review)
    save(out / 'case-review.json', review)
    if old:
        audit(old, out / 'historical-review')
    figures(rows, out / 'figures')
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', type=Path, required=True); p.add_argument('--out', type=Path, required=True); p.add_argument('--existing', type=Path)
    a = p.parse_args(); analyze(a.run, a.out, a.existing)


if __name__ == '__main__':
    main()
