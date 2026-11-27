"""Offline exercise of both workflow Python steps. Pass an adjacent app checkout."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
app = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
workflow = (root / '.github/workflows/publish-channel.yml').read_text()
blocks = [textwrap.dedent(s) for s in re.findall(r"<<'PY'\n(.*?)^          PY$", workflow, re.S | re.M)]
first, policy, preview, wrapper = blocks
compile(wrapper, '<publish wrapper>', 'exec')

def source(path):
    return subprocess.check_output(['git', '-C', app, 'show', 'v1.3.1-r4:' + path]).decode()

def run_step(block):
    for module in list(sys.modules):
        if module == 'channel' or module.startswith('channel.'):
            del sys.modules[module]
    with contextlib.redirect_stdout(io.StringIO()) as output:
        exec(block, {})
    return output.getvalue()

def rejects(fn, error, message):
    try:
        fn()
    except error as exc:
        assert message in str(exc), exc
    else:
        raise AssertionError(message)

with tempfile.TemporaryDirectory() as temp, contextlib.chdir(temp):
    old = Path('existing')
    stable = []
    for rev in (4, 5):
        tag = f'v1.3.1-r{rev}'
        os.environ.update(APP_REPO='fixture', RELEASE_TAG=tag, USIGN='verify-fixture')
        shutil.rmtree('publisher', ignore_errors=True)
        shutil.rmtree('packages', ignore_errors=True)
        shutil.rmtree('download', ignore_errors=True)
        download = Path('download'); download.mkdir()
        sums = {}
        versions = {}
        for name in ('aether-proxy','luci-app-aether-proxy','luci-i18n-aether-proxy-zh-cn','aether-dns','chinadns-ng','aether-xray'):
            noarch = name.startswith('luci') or name == 'aether-proxy' and rev == 4
            if name.startswith('luci-i18n'):
                version = '1.0'
            else:
                make = source(name + '/Makefile')
                v, r = [re.search('^' + k + ':=(\\S+)$', make, re.M)[1] for k in ('PKG_VERSION','PKG_RELEASE')]
                version = f'{v}-{rev if name == "aether-proxy" else r}'
            for arch in (['all'] if noarch else ['aarch64_generic','x86_64']):
                for f in (f'{name}_{version}_{arch}.ipk', f'{name}-{version}{"" if noarch else "_" + arch}.apk'):
                    (download / f).write_bytes(f.encode()); sums[f] = hashlib.sha256(f.encode()).hexdigest()
                    versions[f] = version
        def inventory():
            (download / 'SHA256SUMS').write_text('\n'.join(f'{h}  {f}' for f,h in sums.items()))
        inventory()
        bound = dict(commit='fixture', assets={f:dict(version=versions[f], sha256=h) for f,h in sums.items()})
        def api(cmd):
            path = cmd[-1]
            if 'contents/' in path:
                p = path.split('contents/')[1].split('?')[0]; s = originals[p]
                if rev == 5 and p == 'tools/channel/build.py':
                    s = s.replace('ARCH_ALL = ("aether-proxy", ', 'ARCH_ALL = (')
                if p == 'aether-proxy/Makefile':
                    if rev == 5:
                        s = s.replace('PKGARCH:=all', '')
                    s = re.sub(r'^PKG_RELEASE:=\d+$', f'PKG_RELEASE:={rev}', s, flags=re.M)
                return s.encode()
            if 'git/ref' in path: return b'{"object":{"type":"commit","sha":"fixture"}}'
            body = '<!-- aether-release-inventory-v1\n' + json.dumps(bound) + '\n-->' if rev == 5 else ''
            return json.dumps(dict(tag_name=tag,body=body,draft=False,prerelease=False,assets=[{'name':p.name} for p in download.iterdir()])).encode()
        originals = {p: source(p) for p in ['tools/channel/build.py','tools/data/build.py','tools/data/gfw_static4.src.txt', *[n+'/Makefile' for n in ('aether-proxy','luci-app-aether-proxy','aether-dns','chinadns-ng','aether-xray')]]}
        with patch('subprocess.check_output', side_effect=api), patch('subprocess.run') as commands:
            with patch.dict(os.environ, EXPECTED_COUNT='1'):
                rejects(lambda: run_step(first), SystemExit, 'Expected count assertion')
            with patch.dict(originals, {'aether-dns/Makefile': originals['aether-dns/Makefile']+'\nPKGARCH:=all\n'}):
                rejects(lambda: run_step(first), ValueError, 'differs from package recipes')
            (download/'extra.apk').touch()
            rejects(lambda: run_step(first), SystemExit, 'Expected exactly')
            (download/'extra.apk').unlink()
            swap = next(iter(sums)); (download/swap).rename(download/'other.ipk')
            rejects(lambda: run_step(first), SystemExit, 'does not match tag commit or assets' if rev == 5 else 'Missing/duplicate')
            (download/'other.ipk').rename(download/swap)
            if rev == 5:
                with patch.dict(bound, commit='wrong'):
                    rejects(lambda: run_step(first), SystemExit, 'does not match tag commit')
                with patch.dict(bound['assets'][swap], sha256='0' * 64):
                    rejects(lambda: run_step(first), SystemExit, 'Formal inventory SHA-256 mismatch')
            (download/'SHA256SUMS').write_text('bad')
            rejects(lambda: run_step(first), SystemExit, 'SHA256SUMS mismatch')
            inventory(); run_step(first)
            Path('publisher/tools/channel/stable_policy.py').write_text(policy)
            Path('channel-releases.json').write_text(json.dumps([stable]))
            assert run_step(preview).count('(Release = proposed stable)') == 24
            if rev == 5:
                assert any(c.args[0][0] == 'verify-fixture' and c.kwargs['check'] for c in commands.call_args_list)
                def reject_signature(cmd, **kwargs):
                    if cmd[0] == 'verify-fixture':
                        raise subprocess.CalledProcessError(1, cmd)
                with patch('subprocess.run', side_effect=reject_signature):
                    rejects(lambda: run_step(preview), subprocess.CalledProcessError, 'verify-fixture')
            shutil.copytree('preflight', old, dirs_exist_ok=True)
            stable = [dict(tag_name='channel-stable',draft=False,prerelease=False)]
            Path('channel-releases.json').write_text(json.dumps([stable]))
            assert run_step(preview).count('(Release = proposed stable)') == 24
            if rev == 5:
                backend = json.loads((old/'manifest.json').read_text())['packages']['aether-proxy']
                assert set(backend['previous']['assets']) == {'all'}
                assert set(backend['current']['assets']) == {'aarch64_generic','x86_64'}
                (old / backend['previous']['assets']['all']['ipk']['url']).write_bytes(b'corrupt')
                rejects(lambda: run_step(preview), ValueError, 'Published package bytes differ')
        print(f'{tag}: {len(sums)} files / 24 slots; bad inventory, checksums, republication checked')
