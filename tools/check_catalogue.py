"""Check the software catalogue against the web. Run by hand; it needs network access.

It opens every link once, with a pause between requests, and compares the recorded
release with the latest GitHub release. It reports and never edits the catalogue.

    python tools/check_catalogue.py            # all packages
    python tools/check_catalogue.py su2 meep   # selected packages
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[1] / 'navifield/capability_data/software'
PAUSE_SECONDS = 0.5


def fetch(url):
    """Return (status, final URL); status is an HTTP code or a short error."""
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (catalogue link check)'})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.url
    except urllib.error.HTTPError as exc:
        return exc.code, url
    except (OSError, ValueError) as exc:
        return type(exc).__name__, url
    finally:
        time.sleep(PAUSE_SECONDS)


def links(entry):
    found = [value for value in entry['links'].values() if value]
    found += [entry['license']['source'], entry['release']['source']] + [item['source'] for item in entry['evidence']]
    if 'windows' in entry:
        found.append(entry['windows']['source'])
    return sorted(set(found))


def latest_release(entry):
    repository = entry['links'].get('repository') or ''
    if not re.fullmatch(r'https://github\.com/[^/]+/[^/]+/?', repository):
        return None
    _, final = fetch(repository.rstrip('/') + '/releases/latest')
    return final.rsplit('/tag/', 1)[1] if '/tag/' in final else None


def main(names):
    entries = [json.loads(path.read_text(encoding='utf-8')) for path in sorted(CATALOGUE.glob('*.json'))]
    unknown = set(names) - {entry['id'] for entry in entries}
    if unknown:
        sys.exit(f'Unknown package: {", ".join(sorted(unknown))}')
    problems = 0
    for entry in entries:
        if names and entry['id'] not in names:
            continue
        recorded, latest = entry['release']['version'], latest_release(entry)
        if latest is None:
            note = 'no GitHub release page, check by hand'
        elif latest.rstrip('/') == recorded:
            note = 'current'
        else:
            note = f'GitHub shows {latest}'
            problems += 1
        print(f'{entry["id"]}: {recorded}, {note} (last checked {entry["checked_on"]})')
        for url in links(entry):
            status, _ = fetch(url)
            if status != 200:
                # 403 and 429 usually mean that the site refuses scripts, so open these in a browser.
                print(f'    {status} {url}')
                problems += status not in (403, 429)
    print(f'{problems} to look at')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
