"""Synthetic ruled-form walkthrough and independent review adapter."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import struct
import subprocess

from PIL import ImageOps

from evaluation.form_fixtures import fixtures
from evaluation.form_view import overlay
from evaluation.structure import _detect, _unique_object


def _check(ok):
    if not ok:
        raise ValueError("invalid form report")


def _validate(data, size):
    _check(type(data) is dict and data.keys() == {
        'version', 'width', 'height', 'fields', 'truncated', 'review_required'})
    _check(all(type(data[k]) is int for k in ('version', 'width', 'height')))
    _check(data['version'] == 1 and (data['width'], data['height']) == size)
    _check(data['review_required'] is True and type(data['truncated']) is bool)
    _check(type(data['fields']) is list and len(data['fields']) <= 128)
    last = (0, 0)
    for i, f in enumerate(data['fields'], 1):
        _check(type(f) is dict and f.keys() == {'id', 'panel', 'row', 'status', 'label', 'value'})
        _check(all(type(f[k]) is int for k in ('id', 'panel', 'row')))
        _check(f['id'] == i and 1 <= f['panel'] <= 128 and 1 <= f['row'] <= size[1])
        _check((f['panel'], f['row']) >= last)
        last = (f['panel'], f['row'])
        a, b, status = f['label'], f['value'], f['status']
        for rect in (a, b):
            if rect is not None:
                _check(type(rect) is list and len(rect) == 4 and all(type(v) is int for v in rect))
                x, y, w, h = rect
                _check(0 <= x < x+w <= size[0] and 0 <= y < y+h <= size[1])
        if status == 'label_only':
            _check(a and not b)
        elif status == 'value_only' or (status == 'obscured' and a is None):
            _check(b and not a)
        elif status == 'below':
            _check(a and b and a[1]+a[3] <= b[1])
        else:
            _check(status in ('inline', 'obscured') and a and b and a[0]+a[2] <= b[0]
                   and a[1::2] == b[1::2])
    return data


def analyze(detector, image):
    return _validate(_detect(detector, image, fields=True), image.size)


def _read(gray, rect, reader):
    if rect is None or reader is None:
        return dict(state='unexamined', text=None)
    x, y, w, h = rect
    crop = ImageOps.expand(gray.crop((x, y, x+w, y+h)), 12, fill=255)
    if crop.width * crop.height > 4194304:
        return dict(state='crop_limit', text=None)
    text = reader(crop)
    if text is None:
        return dict(state='failed', text=None)
    _check(type(text) is str and len(text.encode()) <= 65536)
    return dict(state='candidate' if text.strip() else 'unread', text=text)


def review(image, report, *, local_reader=None, engine=None):
    """One review row per proposal. Caller owns authorization and local execution."""
    _validate(report, image.size)
    _check((local_reader is None and engine is None) or
           (callable(local_reader) and isinstance(engine, str) and engine.strip()))
    gray = image.convert('L')
    return _annotate(report, lambda f, key: _read(gray, f[key], local_reader), engine)


def _annotate(report, read, engine):
    """Apply the same withholding and context rules to validated layouts."""
    rows = []
    for f in report['fields']:
        label = read(f, 'label')
        key = ' '.join((label['text'] or '').casefold().split())
        identifier = re.search(r'\b(social security|ssn|passport|national id)\b', key)
        medical = re.search(r'\b(blood|illness\w*|medical|pregnan\w*|hereditary|rh|prenatal)\b', key)
        sensitivity = 'identifier' if identifier else 'health' if medical else 'unknown'
        if f['status'] == 'obscured':
            value = dict(state='obscured', text=None)
        elif identifier:
            value = dict(state='withheld', text=None)
        elif f['status'] == 'label_only':
            value = dict(state='no_entry_detected', text=None)
        else:
            value = read(f, 'value')
        # These are questions for review, never findings of blankness or illegibility.
        alternatives = {'no_entry_detected': ['blank', 'missed_entry', 'heading'],
                        'unread': ['illegible', 'recognition_miss', 'nontext'],
                        'obscured': ['obscured', 'uniform_background']}
        rows.append(dict(**f, label_reading=label, value_reading=value,
                         review_possibilities=alternatives.get(value['state'], []),
                         sensitivity_hint=sensitivity, context_ids=[]))
    # Context is a candidate, not an instruction to normalize a value or
    # propagate a date indefinitely. A heading and a one-row qualifier can coexist.
    headings = {}
    by_row = {}
    for row in rows:
        by_row.setdefault((row['panel'], row['row']), []).append(row)
    for (panel, n), group in by_row.items():
        if n == 1 and len(group) == 1 and group[0]['status'] == 'label_only':
            headings[panel] = group[0]['id']
            continue
        previous = by_row.get((panel, n-1), [])
        for row in group:
            if panel in headings:
                row['context_ids'].append(headings[panel])
            if n > 2 and len(previous) == 1 and previous[0]['status'] == 'label_only':
                text = previous[0]['label_reading']['text'] or ''
                if re.match(r'\s*(?:prior to|before|after|during|at the time of)\b', text, re.I) or text.isupper():
                    row['context_ids'].append(previous[0]['id'])
    return dict(report, engine=engine, cloud_allowed=False, fields=rows)


def _vision(worker, crop):
    # Only the fixed synthetic walkthrough invokes an executable. This is not
    # the packaged draft transport or a grant for arbitrary document ingestion.
    frame = struct.pack('>4sII', b'INK1', *crop.size) + crop.tobytes()
    try:
        result = subprocess.run([str(worker.resolve()), '--inkroute-worker-v1'],
                                input=frame, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={}, timeout=25, check=True)
        _check(len(result.stdout) <= 65536)
        data = json.loads(result.stdout.decode(), object_pairs_hook=_unique_object)
        _check(type(data) is dict and data.keys() == {'version', 'text'})
        _check(type(data['version']) is int and data['version'] == 1 and type(data['text']) is str)
        return data['text']
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--detector', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--vision', type=Path, help='trusted local Vision executable, synthetic only')
    args = parser.parse_args(argv)
    args.output.mkdir(mode=0o700)
    for key, image in fixtures():
        report = analyze(args.detector, image)
        overlay(image, report).save(args.output / f'{key}.png')
        if args.vision:
            evidence = review(image, report, local_reader=lambda crop: _vision(args.vision, crop),
                              engine='Vision (local)')
        else:
            evidence = review(image, report)
        (args.output / f'{key}.json').write_text(json.dumps(evidence, indent=2)+'\n')
        print(key, dict(Counter(f['status'] for f in report['fields'])), 'truncated', report['truncated'])


if __name__ == '__main__':
    main()
