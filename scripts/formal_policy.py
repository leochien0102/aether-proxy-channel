"""Channel-owned limits; only the backend changed architecture at v1.3.1-r5."""
import hashlib
import re


def package_slots(names, arch_all, makefiles):
    # luci.mk generates the standalone translation package as noarch. Other
    # packages default to the SDK architecture unless their recipe says all.
    expected = {'luci-i18n-aether-proxy-zh-cn'}
    for name, text in makefiles.items():
        flags = re.findall(r'^\s*(?:LUCI_)?PKGARCH\s*[:?+]?=\s*([^#\n]*)', text, re.M)
        if flags:
            if [flag.strip() for flag in flags] != ['all']:
                raise ValueError('Unsupported architecture declaration: ' + name)
            expected.add(name)
    if sorted(arch_all) != sorted(expected):
        raise ValueError('Tag architecture policy differs from package recipes')
    return [(name, arch, kind) for name in names
            for arch in (('all',) if name in expected else ('aarch64_generic', 'x86_64'))
            for kind in ('ipk', 'apk')]


def check_published_packages(manifest, directory):
    for entry in manifest['packages'].values():
        for release in (entry['current'], entry.get('previous')):
            for formats in (release or {}).get('assets', {}).values():
                for asset in formats.values():
                    url = asset['url']
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*\.(ipk|apk)', url) or '..' in url:
                        raise ValueError('Unsafe published package filename')
                    data = (directory / url).read_bytes()
                    if len(data) != asset['size'] or hashlib.sha256(data).hexdigest() != asset['sha256']:
                        raise ValueError('Published package bytes differ from signed manifest: ' + url)
