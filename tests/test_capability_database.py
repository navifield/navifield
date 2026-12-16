"""Checks for the offline solver database: sources, index, catalogue and search."""
import contextlib
import io
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from navifield import capability_kb, local_cli, software_catalog
from navifield.capability_search import search

ROOT = Path(__file__).resolve().parents[1]
DATA = capability_kb.DATABASE.parent
WITHHELD = '[internal evidence path withheld]'


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = local_cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def tables(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        names = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return {name: sorted(db.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr) for name in names}


class SourceTest(unittest.TestCase):
    def test_shipped_index_matches_the_json_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            rebuilt = Path(temp) / 'rebuilt.sqlite3'
            capability_kb.build(DATA, rebuilt)
            expected, shipped = tables(rebuilt), tables(capability_kb.DATABASE)
        self.assertEqual(list(expected), list(shipped))
        stale = [name for name in expected if expected[name] != shipped[name]]
        self.assertEqual(stale, [], 'Rebuild capabilities.sqlite3, see docs/capability-database.en.md')

    def test_evidence_is_public_or_marked_as_withheld(self):
        missing = []
        for path in sorted(DATA.glob('*.json')):
            for row in json.loads(path.read_text(encoding='utf-8'))['capabilities']:
                for entries in row['evidence'].values():
                    for entry in entries:
                        source = entry['source']
                        if not (source.startswith('https://') or source == WITHHELD or (ROOT / source).is_file()):
                            missing.append((row['id'], source))
        self.assertEqual(missing, [])


class SoftwareCatalogueTest(unittest.TestCase):
    def test_entries_can_be_listed_and_opened(self):
        code, out, _ = run_cli('capabilities', 'software', '--domain', 'electromagnetics_high_frequency')
        self.assertEqual(code, 0)
        listed = {row['id']: row for row in json.loads(out)}
        self.assertEqual(listed['openems']['depth'], 'catalogue_only')
        self.assertEqual(listed['dolfinx']['depth'], 'capability_records')
        self.assertIn('indexed_version', listed['dolfinx'])
        code, out, _ = run_cli('capabilities', 'software', '--id', 'openems')
        self.assertEqual(code, 0)
        entry = json.loads(out)
        self.assertTrue(entry['release']['source'].startswith('https://') and entry['evidence'])
        self.assertEqual(run_cli('capabilities', 'software', '--id', 'missing')[0], 1)

    def test_every_domain_has_a_package(self):
        with contextlib.closing(capability_kb.connect()) as db:
            self.assertEqual([row['domain'] for row in software_catalog.domains(db) if not row['packages']], [])

    def test_a_bad_entry_is_named_in_the_error(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'data'
            shutil.copytree(DATA, source, ignore=shutil.ignore_patterns('*.sqlite3'))
            path = source / 'software' / 'su2.json'
            entry = json.loads(path.read_text(encoding='utf-8'))
            for change in ({'domains': ['plumbing']}, {'license': {'id': 'LGPL-2.1'}}, {'id': 'other'}, {'checked_on': 'today'}):
                with self.subTest(change):
                    path.write_text(json.dumps(dict(entry, **change)), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'su2.json'):
                        capability_kb.build(source, Path(temp) / 'index.sqlite3')


class SearchTest(unittest.TestCase):
    def test_known_questions_find_a_suitable_answer(self):
        questions = json.loads((ROOT / 'tests/data/search_questions.json').read_text(encoding='utf-8'))['questions']
        failed = []
        for question in questions:
            result = search(question['text'])
            found = {row['id'] for row in result['software'][:3]} | {row['id'] for row in result['records'][:5]}
            found |= {row['solver'] for row in result['records'][:3]}
            if not found & set(question['accept']):
                failed.append((question['text'], sorted(found)))
        self.assertEqual(failed, [])

    def test_unknown_words_are_reported(self):
        result = search('xyzzy drag coefficient')
        self.assertEqual(result['not_found'], ['xyzzy'])
        self.assertEqual(result['records'][0]['id'], 'openfoam_opencfd.force_coefficients')
        nothing = search('xyzzy')
        self.assertEqual((nothing['software'], nothing['records'], nothing['features']), ([], [], []))
        self.assertIn('does not show', nothing['note'])

    def test_one_solver_can_be_selected(self):
        result = search('natural frequency', 'elmer')
        self.assertTrue(result['records'])
        self.assertEqual({row['solver'] for row in result['records'] + result['features']}, {'elmer'})
        self.assertEqual(run_cli('capabilities', 'search', 'drag', '--solver', 'missing')[0], 1)

    def test_feature_names_are_found_in_either_spelling(self):
        for text in ('forceCoeffs', 'forcecoeffs', 'force coeffs'):
            with self.subTest(text):
                self.assertIn('openfoam_opencfd.force_coefficients', [row['id'] for row in search(text)['records']])

    def test_exact_query_accepts_spaces_and_points_to_search(self):
        code, out, err = run_cli('capabilities', 'query', '--output', 'von mises stress')
        self.assertEqual((code, err), (0, ''))
        self.assertTrue(json.loads(out))
        code, out, err = run_cli('capabilities', 'query', '--output', 'drag of a car')
        self.assertEqual((code, json.loads(out)), (0, []))
        self.assertIn('navifield capabilities search', err)


if __name__ == '__main__':
    unittest.main()
