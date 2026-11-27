"""Focused consolidation checks; optional runtime and plotting dependencies stay isolated."""
import asyncio
import builtins
import copy
import json
from pathlib import Path
import shutil
import tomllib
import pytest

from experiments.agent_sandbox.consolidation import reference_eval as ref
from experiments.agent_sandbox.consolidation import lineage


def test_single_command_demo_and_integrity(tmp_path):
    from experiments.agent_sandbox.consolidation import demo
    r=demo.run(tmp_path/'demo',repetitions=1)
    assert r['trials']==24 and r['runtime_executed']is False
    assert r['coordination_correct']==6 and not demo.verify(tmp_path/'demo')
    p=next((tmp_path/'demo/reference/trials').glob('*/*/response.json'))
    p.write_bytes(p.read_bytes()+b' ')
    assert demo.verify(tmp_path/'demo')



def test_scientific_figures_and_same_plan_hash_matching(tmp_path):
    pytest.importorskip('matplotlib')
    from experiments.agent_sandbox.consolidation import science
    root=lineage.REPO/'evaluation/consolidation_20261127'
    r=science.build(tmp_path/'science',root/'reference',root/'lineage')
    assert len(r['figures'])==6 and len(r['tables'])==8
    for fig in r['figures']:
        for ext in ('svg','pdf','png'):assert (tmp_path/'science'/(fig+'.'+ext)).stat().st_size>1000
    assert r['median_workload_delta_s']>0
    assert len(r['matched_plans'])==10



def test_svg_regeneration_matches_preserved_input_evidence(tmp_path):
    pytest.importorskip('matplotlib')
    from experiments.agent_sandbox.consolidation import science
    root=lineage.REPO/'evaluation/consolidation_20261127'
    science.build(tmp_path/'regenerated',root/'reference',root/'lineage')
    assert (tmp_path/'regenerated/planning_latency.svg').read_bytes()==(root/'science/planning_latency.svg').read_bytes()
