"""Offline checks for the RevCity wheel metadata audit."""

from contextlib import redirect_stderr, redirect_stdout
import io
import unittest
from unittest.mock import MagicMock, patch

import wheels

LOCKED, OTHER = 'a' * 64, 'b' * 64


def wheel(tag, digest=OTHER, **fields):
    return dict(filename=f'demo-1.0-{tag}.whl', packagetype='bdist_wheel',
                digests={'sha256': digest}, yanked=False) | fields


def release(*files, **info):
    return {'info': dict(name='Demo', version='1.0') | info, 'urls': list(files)}


class WheelAuditTests(unittest.TestCase):
    def test_fixed_lock_and_invalid_lines(self):
        text = wheels.LOCK.read_text(encoding='utf-8')
        self.assertEqual(len(wheels.parse_lock(text)), 71)
        for pin in ('Demo/evil==1.0', 'demo==1.0?x', 'FLUFL_lock==1.0', 'new-pin==1.0'):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                wheels.parse_lock(text + f'\n{pin} --hash=sha256:{LOCKED}\n')

    def test_tag_coverage(self):
        for tag in ('cp311-cp311-manylinux_2_36_aarch64', 'cp38-abi3-manylinux_2_17_aarch64',
                    'py310-none-manylinux2014_aarch64', 'py2.py3-none-any', 'cp311-none-any'):
            with self.subTest(tag=tag):
                self.assertEqual(wheels.classify('demo', '1.0', LOCKED,
                                 release(wheel(tag, LOCKED))), 'exact')

    def test_rehash_and_unavailable(self):
        mac = wheel('cp311-cp311-macosx_14_0_arm64', LOCKED)
        for ineligible in (wheel('cp311-cp311-manylinux_2_37_aarch64'),
                           wheel('cp311-cp311-manylinux_2_16_aarch64'),
                           wheel('cp311-cp311-manylinux_2_36_x86_64'),
                           wheel('py3-none-any', yanked=True),
                           wheel('py3-none-any', requires_python='>=3.11.19')):
            with self.subTest(file=ineligible):
                self.assertEqual(wheels.classify('demo', '1.0', LOCKED,
                                 release(mac, ineligible)), 'unavailable')
        universal = wheel('py3-none-any', requires_python='>=3.11.18')
        self.assertEqual(wheels.classify('demo', '1.0', LOCKED, release(mac, universal)), 're-hash')
        self.assertEqual(wheels.classify('demo', '1.0', LOCKED,
                         release(mac, wheel('py3-none-any'), requires_python='>=3.12')), 'unavailable')

    def test_malformed_or_unverified_metadata(self):
        exact = wheel('py3-none-any', LOCKED)
        for data in (release(wheel('py3-none-any')), release(exact, version='1.1'),
                     release(exact, wheel('py3-none-any', 'invalid')),
                     release(exact | {'yanked': 'false'}),
                     release(exact | {'requires_python': 'not a specifier'}),
                     release(exact | {'filename': 'other-1.0-py3-none-any.whl'})):
            with self.subTest(data=data), self.assertRaises(ValueError):
                wheels.classify('demo', '1.0', LOCKED, data)

    def test_transport_and_opt_in(self):
        with patch.object(wheels.http.client, 'HTTPSConnection') as connect, redirect_stderr(io.StringIO()):
            for args in ([], ['--pypi'], ['--pypi-metadata', 'demo']):
                with patch.object(wheels.sys, 'argv', ['wheels.py', *args]):
                    self.assertNotEqual(wheels.main(), 0)
            connect.assert_not_called()
        conn = MagicMock()
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 302
        with self.assertRaises(ValueError):
            wheels.release_metadata(conn, 'demo', '1.0')
        response.read.assert_not_called()
        conn.request.assert_called_once_with('GET', '/pypi/demo/1.0/json',
                                             headers={'Accept': 'application/json'})
        response.status = 200
        response.headers.get_content_type.return_value = 'application/json'
        with patch.object(wheels, 'MAX_BYTES', 2):
            for body, remaining in ((b'{} ', 0), (b'{}', 1)):
                response.read.return_value, response.length = body, remaining
                with self.assertRaises(ValueError):
                    wheels.release_metadata(conn, 'demo', '1.0')
            response.length = 0
            self.assertEqual(wheels.release_metadata(conn, 'demo', '1.0'), {})
            response.read.assert_called_with(3)

    def test_completed_audit_with_unavailable(self):
        pins = {'b': ('1.0', LOCKED), 'a': ('1.0', LOCKED)}
        out = io.StringIO()
        with (patch.object(wheels.sys, 'argv', ['wheels.py', '--pypi-metadata']),
              patch.object(wheels, 'parse_lock', return_value=pins),
              patch.object(wheels.ssl, 'SSLContext'),
              patch.object(wheels.http.client, 'HTTPSConnection'),
              patch.object(wheels, 'release_metadata'),
              patch.object(wheels, 'classify', side_effect=['unavailable', 're-hash']) as classify,
              redirect_stdout(out)):
            self.assertEqual(wheels.main(), 0)
        self.assertEqual([call.args[0] for call in classify.call_args_list], ['a', 'b'])
        self.assertEqual(out.getvalue().splitlines(), ['exact: 0', 're-hash: 1', 'unavailable: 1',
                                                      'unavailable names: a', 'changed names: b'])


if __name__ == '__main__':
    unittest.main()
