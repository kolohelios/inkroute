#!/usr/bin/env python3
"""Audit RevCity's macOS lock against PyPI wheel metadata for Linux aarch64."""

from contextlib import closing
import http.client
import json
from pathlib import Path
import re
import signal
import ssl
import sys

from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

LOCK = Path(__file__).resolve().parents[2] / 'adapters/revcity/macos-arm64.txt'
PYTHON = Version('3.11.18')
PLATFORMS = [f'manylinux_2_{n}_aarch64' for n in range(36, 16, -1)] + ['manylinux2014_aarch64']
TAGS = set(cpython_tags((3, 11), ['cp311'], PLATFORMS)) | set(
    compatible_tags((3, 11), 'cp311', PLATFORMS))
SHA256 = re.compile(r'[0-9a-f]{64}')
PIN = re.compile(rf'([A-Za-z0-9_.-]+)==([0-9]+(?:\.[0-9]+)+) --hash=sha256:({SHA256.pattern})')
MAX_BYTES = 8 * 1024 * 1024


def parse_lock(text):
    pins = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = PIN.fullmatch(line)
        if not match:
            raise ValueError(f'Invalid lock line {number}')
        name, version, digest = match.groups()
        name = canonicalize_name(name, validate=True)
        if name in pins:
            raise ValueError(f'Duplicate pin: {name}')
        pins[name] = (version, digest)
    if len(pins) != 71:
        raise ValueError('Expected 71 unique pins')
    return pins


def release_metadata(conn, name, version):
    # Only called with canonical names and numeric versions from the fixed lock.
    conn.request('GET', f'/pypi/{name}/{version}/json', headers={'Accept': 'application/json'})
    with conn.getresponse() as response:
        if response.status != 200:
            raise ValueError(f'PyPI HTTP {response.status}')
        if response.headers.get_content_type() != 'application/json':
            raise ValueError('Expected PyPI JSON')
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or response.length not in (0, None):
            raise ValueError('Oversized or incomplete PyPI response')
    return json.loads(data)


def python_spec(value):
    if value is not None and not isinstance(value, str):
        raise ValueError('Invalid Requires-Python')
    return SpecifierSet(value or '')


def classify(name, version, locked, data):
    info, files = data['info'], data['urls']
    release = (name, Version(version))
    if (canonicalize_name(info['name'], validate=True), Version(info['version'])) != release:
        raise ValueError('Unexpected release identity')
    if not isinstance(files, list):
        raise ValueError('Expected a list of release files')
    release_python = python_spec(info.get('requires_python'))
    listed = set()
    eligible = set()
    for file in files:
        digest = file['digests']['sha256']
        filename, kind = file['filename'], file['packagetype']
        if not SHA256.fullmatch(digest) or not isinstance(filename, str) or not filename:
            raise ValueError('Invalid release filename or SHA-256')
        if not isinstance(kind, str) or not kind or (kind == 'bdist_wheel') != filename.endswith('.whl'):
            raise ValueError('Invalid release file type')
        listed.add(digest)
        if kind != 'bdist_wheel':
            continue
        wheel_name, wheel_version, _, tags = parse_wheel_filename(filename)
        if (wheel_name, wheel_version) != release or not isinstance(file['yanked'], bool):
            raise ValueError('Invalid wheel identity or yank status')
        spec = python_spec(file.get('requires_python')) or release_python
        if not file['yanked'] and tags & TAGS and spec.contains(PYTHON):
            eligible.add(digest)
    if locked not in listed:
        raise ValueError('Lock SHA-256 not listed by PyPI')
    return 'exact' if locked in eligible else 're-hash' if eligible else 'unavailable'


def main():
    if sys.argv[1:] != ['--pypi-metadata']:
        print(f'Usage: {sys.argv[0]} --pypi-metadata', file=sys.stderr)
        return 2
    groups = {status: [] for status in ('exact', 're-hash', 'unavailable')}
    label = str(LOCK)
    # A POSIX wall-clock cutoff also covers DNS and slow-drip responses.
    previous = signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(165)
    try:
        pins = parse_lock(LOCK.read_text(encoding='utf-8'))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.load_default_certs()
        with closing(http.client.HTTPSConnection('pypi.org', timeout=8, context=tls)) as conn:
            for name, (version, digest) in sorted(pins.items()):
                label = f'{name}=={version}'
                data = release_metadata(conn, name, version)
                groups[classify(name, version, digest, data)].append(name)
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f'{label}: {exc}', file=sys.stderr)
        return 1
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    for status, names in groups.items():
        print(f'{status}: {len(names)}')
    print('unavailable names:', ', '.join(groups['unavailable']))
    print('changed names:', ', '.join(groups['re-hash']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
