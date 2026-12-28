"""Publish in-memory study snapshots through the existing Open sample table contract."""
from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

import numpy as np

from ..project import init_project
from ..run_evidence_sources import capture
from ..sample_bundle import export_bundle
from ..surrogate.data import from_bundle, require
from .study import _sha, _write


def capture_dataset(dataset, folder, *, identity, version, citation, evidence_class):
    """Capture one sample-bundle/1 per target. Return pins after an exact round trip.

    The CSV grouping key is the parameter tuple. This conversion is one-to-one
    only. The attachment keeps original physical keys, source receipts and IDs.
    """
    p = dataset.problem
    require(not p.inputs and p.parameters, 'Only scalar condition inputs supported')
    require(evidence_class in ('synthetic', 'numerical', 'historical_numerical'),
            'Declare synthetic, numerical or historical_numerical evidence')
    require(all(isinstance(v, str) and v.strip() for v in (identity, version, citation)), 'Missing attribution')
    require(len(set(s.group for s in dataset.samples)) == len(dataset.samples), 'Multiple rows per physical group')
    fingerprint = dataset.fingerprint
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    project = folder/'project'
    init_project(project)
    content = project/'content'
    plan = {role: [list(s.parameters.values()) for s in dataset.partition(role)]
            for role in ('train', 'validation', 'test')}
    group_path, source_path = content/'groups.json', content/'lineage.json'
    _write(group_path, plan)
    _write(source_path, dict(problem=p.describe(), physical_groups=dataset.inventory(),
                             provenance=dataset.provenance, fingerprint=fingerprint))
    pins = {}
    for index, target in enumerate(p.fields):
        path = content/f'samples-{index}.csv'
        with path.open('x', encoding='utf8', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow([*p.parameters, *p.axes, target])
            for s in dataset.samples:
                for i, j in np.ndindex(p.shape):
                    writer.writerow([*s.parameters.values(), p.coordinates[0][i],
                                     p.coordinates[1][j], s.fields[target][i, j]])
        meta = dict(dataset_id=f'{identity}-{index}', source_kind='external_simulation',
                    source_version=version, citation=citation, scope=p.scope, reference=None,
                    features=[*p.parameters, *p.axes], group_by=list(p.parameters), target=target,
                    units={**p.parameters, **p.axes, target: p.fields[target]})
        receipt = capture(project, {
            'producer': dict(program=identity, version=version, origin='external'),
            'input_versions': {'dataset_sha256': fingerprint},
            'conditions': {'sample_spec': meta, 'evidence_class': evidence_class},
            'files': [dict(role=role, path=f'content/{file.name}', sha256=_sha(file))
                      for role, file in [('sample_table', path), ('group_plan', group_path),
                                         ('study_lineage', source_path)]],
        })
        file = receipt['files'][0]
        spec = dict(meta, csv_path=file['path'], csv_sha256=file['sha256'])
        bundle = folder/f'samples-{index}.json'
        export_bundle(project, receipt['run_id'], spec, bundle)
        digest = _sha(bundle)
        spec_problem = replace(p, fields={target: p.fields[target]})
        reopened = from_bundle(project, bundle, digest, spec_problem, plan)
        for before, after in zip(dataset.samples, reopened.samples, strict=True):
            require(before.id == after.id and before.group == after.group and before.split == after.split
                    and before.parameters == after.parameters
                    and np.array_equal(before.fields[target], after.fields[target]), 'Bundle round-trip mismatch')
        pins[target] = dict(run_id=receipt['run_id'], file=bundle.name, sha256=digest)
    _write(folder/'pins.json', dict(bundles=pins, split=plan, problem=p.describe(),
                                  evidence_class=evidence_class, dataset_sha256=fingerprint))
    return pins
