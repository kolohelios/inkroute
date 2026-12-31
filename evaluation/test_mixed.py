"""Synthetic cross-layer acceptance. No model or private data required."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import mixed, structure
from evaluation.alternatives import recorded


class Evidence(unittest.TestCase):
    @patch('evaluation.mixed.subprocess.run')
    def test_evidence_is_bound_to_exact_frame_and_runtime(self, command):
        data = dict(recorded(), runtime_sha256='a'*64)
        frame = Image.new('L', (384, 88), 255)
        data['crop_sha256'] = sha256(frame.tobytes()).hexdigest()
        config = ['probe', 'worker', data['runtime_sha256'], 'python', 'verifier']
        command.return_value.stdout = json.dumps(data).encode()
        self.assertEqual(mixed._evidence(config, frame), data)
        changed = frame.copy()
        changed.putpixel((3, 1), 0)
        with self.assertRaises(ValueError):
            mixed._evidence(config, changed)
        for key, bad in [('runtime_sha256', '0'*64), ('calibrated', True), ('alternatives', {})]:
            command.return_value.stdout = json.dumps(dict(data, **{key: bad})).encode()
            with self.subTest(key=key), self.assertRaises(ValueError):
                mixed._evidence(config, frame)


@unittest.skipUnless(os.environ.get('INKROUTE_STRUCTURE'), 'build the structure example first')
class Mixed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = Path(os.environ['INKROUTE_STRUCTURE'])
        cls.key, cls.image = next(mixed.fixtures())
        cls.plan = structure._detect(cls.detector, cls.image, mixed=True)

    def test_independent_bands_and_comparisons(self):
        original = deepcopy(self.plan)
        calls = []
        def vision(crop):
            calls.append(crop.size)
            return 'band' if crop.width == self.image.width else 'structured'
        def comparison(crop):
            self.assertEqual(calls[-1], crop.size)
            return dict(engine='test', text='different', alternatives=None)
        r = mixed._run(self.plan, self.image, vision, comparison)
        self.assertEqual(self.plan, original)
        self.assertFalse(r['cloud_allowed'])
        self.assertEqual(r['plain']['text'].splitlines(), ['band']*len(self.plan['bands']))
        self.assertEqual([(l['upper'], l['lower']) for l in r['links']], [(1,3),(2,4),(3,5),(4,6)])
        self.assertEqual([t['status'] for t in r['items'] if t['role'] == 'value'], ['disagreement']*3)
        self.assertEqual(sum(t['status'] == 'empty' for t in r['items']), 1)
        self.assertEqual(r['counts']['comparison'], 3)
        self.assertEqual(r['fields'][-1]['value_reading']['state'], 'obscured')
        self.assertIsNone(r['fields'][1]['value_reading']['text'])
        self.assertEqual(len(r['plain']['suppressed']), 1)
        self.assertEqual(mixed.score(r, mixed.REFERENCES[self.key])['names']['extra'], 5)

    def test_identifier_and_mask_exclusion(self):
        bands = []
        def reader(crop):
            if crop.width == self.image.width:
                bands.append(crop)
            return 'Passport number'
        r = mixed._run(self.plan, self.image, reader, lambda _: self.fail('withheld comparison'))
        self.assertEqual(len(r['plain']['suppressed']), 4)
        for t in r['items']:
            if t['role'] in ('mask', 'value'):
                self.assertEqual((t['status'], t['attempts']), ('withheld', []))
        for band, rect in zip(bands, self.plan['bands'], strict=True):
            for x, y, w, h in r['plain']['suppressed']:
                top = max(y, rect[1]) - rect[1]
                end = min(y+h-rect[1], rect[3])
                if top < end:
                    self.assertEqual(band.crop((x, top, x+w, end)).getextrema(), (255,255))

    def test_bad_references_cannot_start_a_reader(self):
        for mutate in [lambda p: p['bands'][0].__setitem__(1, 1),
                       lambda p: p['targets'][0].update(source=True),
                       lambda p: p['targets'].pop(),
                       lambda p: p['bodies'].append([1, [0,0,50,50]]),
                       lambda p: p['forms']['fields'][0].update(panel=1),
                       lambda p: next(t for t in p['targets'] if t['role']=='mask').update(route='vision')]:
            plan = deepcopy(self.plan)
            mutate(plan)
            with self.assertRaises(ValueError):
                mixed._run(plan, self.image, lambda _: self.fail('unexpected OCR'))
        plan = deepcopy(self.plan)
        plan['forms']['truncated'] = True
        r = mixed._run(plan, self.image, lambda _: self.fail('incomplete layout'))
        self.assertTrue(r['truncated'])
        self.assertFalse(r['counts'])

    def test_failed_bands_remain_visible(self):
        r = mixed._run(self.plan, self.image, lambda _: None)
        self.assertFalse(r['plain']['text'])
        self.assertTrue(all(b['status'] == 'failed' for b in r['plain']['bands']))

    def test_walkthrough_has_no_implicit_reader(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'mixed'
            mixed.main(['--detector', str(self.detector), '--output', str(out)])
            self.assertEqual(len(list(out.glob('*.png'))), 3)
            for key in mixed.REFERENCES:
                r = json.loads((out/f'{key}.json').read_text())
                self.assertFalse(r['counts'])
                self.assertFalse(r['truncated'])
                if key != self.key:
                    self.assertEqual((r['links'],r['fields']), ([],[]))
