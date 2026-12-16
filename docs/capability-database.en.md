# Maintain the solver database

[中文](capability-database.md)

The offline database has two levels.

- **Capability records** say what one version of a solver can compute, which inputs and conditions it needs, and where the evidence is. Nine packages have them.
- **The software catalogue** has one short entry per open-source package: field, licence, latest checked release, what to check first, and sources. `catalogue_only` means that the package has no capability records.

The JSON files in `navifield/capability_data` are the source. `capabilities.sqlite3` is built from them.

## Add a package

1. Copy `navifield/capability_data/software/su2.json` to `<id>.json` and replace every field. The file name must match `id`. The allowed fields of use are listed in `navifield/software_catalog.py`.
2. Open each source you cite. Take the licence from the project's own licence file and the release from its release page. Use `null` for a release date you cannot find.
3. State in `evidence` what each source confirms. Set `checked_on` to the day you read them.
4. Write `summary` and `check_first` in English and Chinese. `check_first` is engineering advice, so keep it to points a newcomer is likely to miss.

Licence ids in the catalogue are short forms. Whether later licence versions are allowed was mostly not checked, so read the linked licence before redistributing anything.

## Add a capability record

Add it to `navifield/capability_data/<solver>.json`, and add its id to the matching `manual_modules` entry. Link the official documentation of the same version. Leave `integration`, `workstation` and `reference` empty unless the calculation was actually run. Every evidence source must be a public link, a file in this repository or `[internal evidence path withheld]`.

## Teach the search a new term

Edit `navifield/capability_data/search/terms.json`. Phrases in one `groups` row mean the same. A `related` row works one way: a question that uses an `asked` phrase also looks for the `look_for` phrases. Add the question that failed to `tests/data/search_questions.json`.

## Rebuild and test

Run from the repository root, with the repository installed as `python -m pip install -e ".[test]"`. Delete `navifield/capability_data/capabilities.sqlite3` first, because the build does not overwrite it.

```
python -c "from navifield import capability_kb; capability_kb.build()"
python -m pytest tests/test_capability_database.py
```

Commit the JSON files and the rebuilt index together. Before a release, run `python tools/check_catalogue.py`. It reports dead links and newer releases, and changes nothing.
