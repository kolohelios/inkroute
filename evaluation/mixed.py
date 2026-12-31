"""Synthetic mixed-page walkthrough. No remote engine, retry or winner."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from PIL import ImageDraw, ImageOps

from evaluation import diagram, forms, page_evidence, structure
from evaluation.metrics import edits, normalize
from evaluation.mixed_fixtures import fixtures, REFERENCES
from evaluation.mixed_view import overlay


def _check(ok):
    if not ok:
        raise ValueError('invalid mixed evidence')


def _validate(plan, size):
    _check(type(plan) is dict and plan.keys() == {'version', 'structure', 'diagram', 'forms', 'bands', 'targets', 'bodies'})
    _check(type(plan['version']) is int and plan['version'] == 1)
    regions = structure._validate(plan['structure'], size)['regions']
    nodes = diagram._validate(plan['diagram'], size)['nodes']
    fields = forms._validate(plan['forms'], size)['fields']
    _check([(n['id'], n['bounds']) for n in nodes] ==
           [(i, r['bounds']) for i, r in enumerate(regions, 1) if r['kind'] == 'shape'])
    expected = [('node', n['id'], n['bounds'], {'skip'} if n['ink'] == 'no_mark_detected' else {'vision'})
                for n in nodes]
    for f in fields:
        _check(f['panel'] <= len(regions) and regions[f['panel']-1]['kind'] == 'ruled')
        if f['label']:
            expected.append(('label', f['id'], f['label'], {'vision'}))
        if f['status'] == 'obscured':
            expected.append(('mask', f['id'], f['value'], {'skip'}))
        elif f['value']:
            expected.append(('value', f['id'], f['value'], {'vision', 'compare_line'}))
    expected.extend(('text', i, r['bounds'], {'vision', 'skip', 'compare_line'})
                    for i, r in enumerate(regions, 1) if r['kind'] == 'text')
    _check(type(plan['targets']) is list and len(expected) == len(plan['targets']))
    for target, (role, source, bounds, routes) in zip(plan['targets'], expected):
        _check(type(target) is dict and target.keys() == {'role', 'source', 'bounds', 'route'})
        _check(target['role'] == role and type(target['source']) is int and target['source'] == source)
        _check(target['bounds'] == bounds and all(type(x) is int for x in target['bounds']))
        _check(type(target['route']) is str and target['route'] in routes)
        if target['route'] == 'compare_line':
            w, h = bounds[2:]
            _check(h <= w and w+24 <= (h+24)*16)
    marked = {n['id']: n['bounds'] for n in nodes if n['ink'] == 'marked'}
    _check(type(plan['bodies']) is list and len(plan['bodies']) <= len(marked))
    for entry in plan['bodies']:
        _check(type(entry) is list and len(entry) == 2)
        source, rect = entry
        _check(type(source) is int and source in marked)
        x, y, w, h = marked.pop(source)
        _check(type(rect) is list and len(rect) == 4 and all(type(v) is int for v in rect))
        a, b, c, d = rect
        _check(a == max(0, x-w//9) and b == max(0, y-h//18) and a+c == min(size[0], x+w+w//9)
               and y+3*h//5 <= b+d < y+h)
    y = 0
    _check(type(plan['bands']) is list and 1 <= len(plan['bands']) <= 25)
    for rect in plan['bands']:
        _check(type(rect) is list and len(rect) == 4 and all(type(x) is int for x in rect))
        _check(rect[:3] == [0, y, size[0]] and 0 < rect[3] <= 640)
        y += rect[3]
    _check(y == size[1])
    return plan


def _evidence(config, crop):
    executable, worker, pin, python, verifier = config
    result = subprocess.run([executable, worker, pin, python, verifier, '--mixed'], env={},
                            input=crop.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=140, check=True)
    _check(len(result.stdout) <= 2**20)
    data = json.loads(result.stdout.decode(), object_pairs_hook=structure._unique_object)
    _check(type(data) is dict and data.keys() == {'version', 'review_required', 'calibrated', 'engine',
           'runtime_sha256', 'crop_sha256', 'width', 'height', 'text', 'alternatives'})
    _check(type(data['version']) is int and data['version'] == 1 and data['review_required'] is True
           and data['calibrated'] is False and data['engine'] == 'revcity-july-2025')
    _check(data['runtime_sha256'] == pin and data['crop_sha256'] == sha256(crop.tobytes()).hexdigest())
    _check(type(data['width']) is int and type(data['height']) is int and
           (data['width'], data['height']) == crop.size and type(data['text']) is str)
    if data['alternatives'] is not None:
        # Standalone evidence puts calibration on the envelope; draft attempts
        # carry it inside alternatives. Preserve the original wire object.
        _check(type(data['alternatives']) is dict and 'calibrated' not in data['alternatives'])
        page_evidence.validate(dict(data['alternatives'], calibrated=data['calibrated']), data['text'])
    return data


def _status(text):
    if text is None:
        return 'failed'
    _check(type(text) is str and len(text.encode()) <= 65536)
    return 'candidate' if text.strip() else 'unread'


def _run(plan, image, vision, compare=None):
    """Only for separately authorized local experiments with trusted readers."""
    _validate(plan, image.size)
    gray = image.convert('L')
    items = [dict(t, id=i, attempts=[], status='unexamined') for i, t in enumerate(plan['targets'], 1)]
    index = {(t['role'], t['source']): t for t in items}
    truncated = any(plan[k]['truncated'] for k in ('structure', 'forms', 'diagram'))
    blocked = plan['forms']['truncated'] or plan['structure']['truncated']
    suppressed = [t['bounds'] for t in items if t['role'] == 'mask']
    # Separate evaluation passes. Enforce both count and pixel budgets per pass.
    counts, pixels = Counter(), Counter()

    def read(item):
        role = item['role']
        if item['route'] == 'skip':
            item['status'] = {'node': 'empty', 'mask': 'withheld'}.get(role, 'unexamined')
            return
        if blocked or not vision:
            return
        x, y, w, h = item['bounds']
        if role != 'band' and any(x < u+a and x+w > u and y < v+b and y+h > v for u,v,a,b in suppressed):
            item['status'] = 'withheld'
            return
        pad = 0 if role == 'band' else 12
        cost = (w+pad*2)*(h+pad*2)
        group = role if role in ('band', 'label') else 'content'
        dual = item['route'] == 'compare_line' and compare is not None
        if counts[group] >= 32 or pixels[group]+cost > 4194304 or (dual and counts['comparison'] >= 16):
            item['status'] = 'limit'
            return
        counts[group] += 1
        pixels[group] += cost
        crop = ImageOps.expand(gray.crop((x,y,x+w,y+h)), pad, fill=255)
        item.update(padding=pad, crop_sha256=sha256(crop.tobytes()).hexdigest())
        text = vision(crop.copy())
        item['status'] = _status(text)
        item['attempts'].append(dict(engine='vision', text=text, state=item['status']))
        if dual:
            counts['comparison'] += 1
            alt = compare(crop)
            state = _status(alt['text'])
            item['attempts'].append(dict(alt, state=state))
            if text != alt['text']:
                item['status'] = 'disagreement'

    def field_read(f, role):
        if f[role] is None:
            return dict(state='unexamined', text=None)
        item = index[role, f['id']]
        read(item)
        # References, not a chosen text, for compared fields.
        single = len(item['attempts']) == 1
        return dict(item_id=item['id'], state=item['status'] if single or not item['attempts'] else 'compared',
                    text=item['attempts'][0]['text'] if single else None)

    fields = forms._annotate(plan['forms'], field_read, 'vision' if vision else None)['fields']
    for f in fields:
        if f['value'] and f['value_reading']['state'] == 'withheld':
            index['value', f['id']]['status'] = 'withheld'
            suppressed.append(f['value'])
    bodies = dict(plan['bodies'])
    for item in items:
        if item['role'] in ('node', 'mask', 'text'):
            read(item)
        if item['role'] == 'node' and item['source'] in bodies:
            # Different scopes, not competing readings of the same pixels.
            body = dict(role='body', bounds=bodies[item['source']], route='vision',
                        status='unexamined', attempts=[])
            read(body)
            item['body'] = body
    # Independent OCR, not concatenated labels or node text. Exclude detected masks
    # and identifier entries even though the bands are strictly local.
    for x,y,w,h in suppressed:
        ImageDraw.Draw(gray).rectangle((x,y,x+w-1,y+h-1), fill=255)
    bands = []
    for rect in plan['bands']:
        band = dict(role='band', route='vision', bounds=rect, attempts=[], status='unexamined')
        read(band)
        bands.append(band)
    # Keep a line slot for each non-reading and report gaps outside literal text.
    text = '\n'.join(b['attempts'][0]['text'] if b['status'] == 'candidate' else '' for b in bands)
    gaps = [i for i,b in enumerate(bands, 1) if b['status'] != 'candidate']
    return dict(version=1, review_required=True, cloud_allowed=False, truncated=truncated,
                source_rgb_sha256=sha256(image.convert('RGB').tobytes()).hexdigest(),
                structure=plan['structure'], nodes=plan['diagram']['nodes'], links=plan['diagram']['links'],
                unresolved=plan['diagram']['unresolved'], fields=fields, items=items,
                plain=dict(bands=bands, suppressed=suppressed, gaps=gaps, text=text if text.strip() else ''),
                counts=dict(counts))


def run(detector, image, vision=None, compare=None):
    return _run(structure._detect(detector, image, mixed=True), image, vision, compare)


def score(report, reference):
    """Score the Vision control explicitly, not a per-target oracle or winner."""
    readings = {}
    for item in report['items']:
        for attempt in item['attempts']:
            if attempt['engine'] == 'vision' and attempt['state'] == 'candidate':
                readings[item['role'], item['source']] = normalize(attempt['text'])
    names = {i: t for (role, i), t in readings.items() if role == 'node'}
    links = [(names[e['upper']], names[e['lower']]) for e in report['links']
             if e['upper'] in names and e['lower'] in names]
    pairs = [(readings['label', i], readings['value', i]) for i in range(1, len(report['fields'])+1)
             if ('label', i) in readings and ('value', i) in readings]

    def matched(actual, expected):
        hits = sum((Counter(actual) & Counter(expected)).values())
        return dict(exact=hits, expected=len(expected), extra=len(actual)-hits)

    text = normalize(reference['text'])
    return dict(plain_edits=edits(text, normalize(report['plain']['text'])), plain_chars=len(text),
                names=matched(names.values(), list(map(normalize, reference['names']))),
                named_links=matched(links, [(normalize(a), normalize(b)) for a,b in reference['links']]),
                fields=matched(pairs, [(normalize(a), normalize(b)) for a,b in reference['pairs']]),
                comparisons=sum(len(t['attempts']) == 2 for t in report['items']),
                disagreements=sum(t['status'] == 'disagreement' for t in report['items']))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--detector', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--vision', type=Path, help='trusted local Vision executable')
    parser.add_argument('--compare', nargs=5, metavar=('PROBE', 'WORKER', 'PIN', 'PYTHON', 'VERIFIER'))
    args = parser.parse_args(argv)
    if args.compare and not args.vision:
        parser.error('--compare also requires --vision')
    args.output.mkdir(mode=0o700)
    for key, image in fixtures():
        report = run(args.detector, image,
                     (lambda c: forms._vision(args.vision, c)) if args.vision else None,
                     (lambda c: _evidence(args.compare, c)) if args.compare else None)
        overlay(image, report).save(args.output / f'{key}.png')
        (args.output / f'{key}.json').write_text(json.dumps(report, indent=2)+'\n')
        if args.vision:
            # Never publish a failed partial run as a standalone transcription.
            if all(b['status'] in ('candidate', 'unread') for b in report['plain']['bands']):
                (args.output / f'{key}.txt').write_text(report['plain']['text'], encoding='utf-8')
            print(key, score(report, REFERENCES[key]))
        else:
            print(key, len(report['items']), 'targets', len(report['links']), 'paths')


if __name__ == '__main__':
    main()
