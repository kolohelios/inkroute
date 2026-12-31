"""Offline field geometry, state, context and local reader tests."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation.forms import _validate, _vision, analyze, fixtures, main, review


def field(i, label, value, *, panel=1, row=None, status='inline'):
    return dict(id=i, panel=panel, row=row or i, status=status, label=label, value=value)


class Forms(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (300, 256), 'white')
        self.report = dict(version=1, width=300, height=256, review_required=True, truncated=False,
                           fields=[field(1, [10, 3, 210, 30], None, status='label_only'),
                                   field(2, [10, 50, 159, 30], None, status='label_only'),
                                   field(3, [10, 90, 75, 30], [100, 90, 105, 30]),
                                   field(4, [10, 140, 75, 30], [100, 140, 105, 30]),
                                   field(5, [10, 180, 75, 30], [100, 180, 105, 30], panel=2)])

    def test_context_is_local_and_raw_values_survive(self):
        texts = iter(['Store', 'Before shipment:', 'Mass', ' 6 kg.', 'Mass', '', 'Mass', None])
        rows = review(self.image, self.report, local_reader=lambda _: next(texts), engine='test')
        self.assertIs(rows['cloud_allowed'], False)
        self.assertEqual([f['context_ids'] for f in rows['fields']], [[], [1], [1, 2], [1], []])
        values = [f['value_reading'] for f in rows['fields']]
        self.assertEqual([v['state'] for v in values], ['no_entry_detected', 'no_entry_detected',
                                                       'candidate', 'unread', 'failed'])
        self.assertEqual(values[2]['text'], ' 6 kg.')
        self.assertIn('blank', rows['fields'][0]['review_possibilities'])
        self.assertIn('illegible', rows['fields'][3]['review_possibilities'])
        self.assertEqual(review(self.image, self.report)['fields'][2]['value_reading']['state'], 'unexamined')

    def test_suspected_masks_and_identifier_values_never_reach_reader(self):
        self.report['fields'][2]['status'] = 'obscured'
        texts = iter(['Heading', 'Section', 'Code', 'Passport number:', 'Medical notes', 'none'])
        def read(crop):
            self.assertEqual(crop.height, 54)
            return next(texts)
        rows = review(self.image, self.report, local_reader=read, engine='test')['fields']
        self.assertEqual([r['value_reading']['state'] for r in rows[2:]], ['obscured', 'withheld', 'candidate'])
        self.assertEqual([r['sensitivity_hint'] for r in rows[2:]], ['unknown', 'identifier', 'health'])

    def test_protocol_before_reading(self):
        for key, val in [('label', [1, 2, 0, 1]), ('id', True), ('row', 0), ('panel', 129),
                         ('value', [99, 90, 300, 30]), ('value', None), ('status', 'below'),
                         ('value', [15, 90, 30, 30]), ('approval', True)]:
            data = deepcopy(self.report)
            data['fields'][2][key] = val
            with self.subTest(key=key), self.assertRaises(ValueError):
                _validate(data, self.image.size)

    @patch('evaluation.forms.subprocess.run')
    def test_vision_transport(self, run):
        for raw in [b'{}', b'{"version":true,"text":""}', b'{"version":1,"text":"","text":"x"}', b'x'*65537]:
            run.return_value.stdout = raw
            self.assertIsNone(_vision(Path('fixture'), self.image.convert('L')))
        run.side_effect = subprocess.TimeoutExpired('fixture', 25)
        self.assertIsNone(_vision(Path('fixture'), self.image.convert('L')))

    @unittest.skipUnless(os.environ.get('INKROUTE_STRUCTURE'), 'build structure example first')
    def test_synthetic_end_to_end(self):
        detector = Path(os.environ['INKROUTE_STRUCTURE'])
        mixed, black, unruled = [analyze(detector, im)['fields'] for _, im in fixtures()]
        self.assertEqual([r['status'] for r in mixed], ['inline']*4 + ['label_only', 'obscured',
                                                                   'label_only', 'inline', 'below'])
        for f, x, y in zip(mixed, [270, 265, 647, 260, None, 320, None, 300, 160],
                           [66, 130, 130, 194, None, 320, None, 450, 580], strict=True):
            if x is not None:
                a, b, w, h = f['value']
                self.assertTrue(a <= x < a+w and b <= y < b+h)
        self.assertEqual(sum(f['status'] == 'value_only' for f in black), 3)
        self.assertFalse(any(f['status'] in ('inline', 'below') for f in black))
        self.assertEqual(unruled, [])
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'forms'
            main(['--detector', str(detector), '--output', str(output)])
            self.assertEqual(len(list(output.iterdir())), 6)
