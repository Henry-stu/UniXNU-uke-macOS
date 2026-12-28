#!/usr/bin/env python3
"""Pack the NativeMetal V2 (macOS 27.3 / uke) GPU addon blob (NGPUADD2) for the payload.

The blob is the NGPUADD2 format read by DarwinBoot and `native_gpu_addon_install`
(see scripts/make-gpu-addon.py in UniXNU/UniXNU for the V1 packer and
scripts/check-gpu-addon-host.py for the parser): a 24-byte header, then per file
u32 path bytes (with NUL), u32 mode, u64 size, u64 compressed size, the path
padded to 8 bytes and one zlib stream padded to 8 bytes.

This packer is the V2 counterpart of `make-gpu-addon.py --publish --no-daemon
--prefix GPUBundles` (which hard-codes the V1 AdaenoMetal bundle name):

  * `GPUBundles/NativeAdrenoMetalV2.bundle/...`  the NativeMetal V2 arm64e bundle
    built by scripts/build-nativemetal-v2.py (executable 0755, other files 0644)
  * `GPUBundles/NativeAdrenoMetal.publish` and `GPUBundles/NativeAdrenoMetalV2.publish`
    BOTH markers: the V2 binary at 0xd5f83f checks NativeAdrenoMetal.publish and the
    V2 frontend also checks NativeAdrenoMetalV2.publish (docs/BRINGUP-MACOS27-UKE-20261219.md)
  * arbitrary extra files (`--add PREFIX=DIR`, e.g. bootshim/apfs_boot_util,
    bin/unixnu-absentd, Library/User Template/Non_localized/.skipbuddy,
    Library/LaunchDaemons/*.plist, test/share/manual-session)

The report lists every entry and the SHA-256 CodeDirectory CDHash (20 bytes,
`ldid -h`/codesign semantics) of each Mach-O entry. Those CDHashes are the ones
to append to the owner trust module (`trust-append-module.py`, or
`build-boot-runtime.py`'s addon_hashes + trust-append path):

  python3 UniXNU/scripts/bundle-ipsw-trust.py apple-trust.bundle STATIC SYS APP
  python3 UniXNU/scripts/trust-append-module.py apple-trust.bundle owner-trust.bundle <cdhashes...>

Self-test (no macOS, no addon inputs):
  python3 scripts/build-v2-addon.py --self-test
"""
import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

MAGIC = b'NGPUADD2'
ENTRY = struct.Struct('<IIQQ')
HEADER = struct.Struct('<8sIIQ')
MACHO_MAGICS = (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe')


def pad(data):
    return data + bytes(-len(data) % 8)


def is_macho(data):
    return data[:4] in MACHO_MAGICS


def cdhash(data):
    """SHA-256 CodeDirectory digest truncated to 20 bytes; same as check-gpu-addon-host.py cdhash()."""
    if len(data) < 32 or struct.unpack_from('<I', data, 0)[0] != 0xfeedfacf:
        raise ValueError('not a 64-bit Mach-O')
    ncmds, = struct.unpack_from('<I', data, 16)
    at = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, at)
        if cmd == 0x1d:  # LC_CODE_SIGNATURE
            off, length = struct.unpack_from('<II', data, at + 8)
            if off + length > len(data) or length < 12:
                raise ValueError('code signature outside the file')
            superblob = data[off:off + length]
            if struct.unpack_from('>I', superblob, 0)[0] != 0xfade0cc0:
                raise ValueError('signature is not a SuperBlob')
            count, = struct.unpack_from('>I', superblob, 8)
            for index in range(count):
                blob_type, blob_off = struct.unpack_from('>II', superblob, 12 + 8 * index)
                if blob_type != 0:
                    continue
                if blob_off + 8 > len(superblob) or struct.unpack_from('>I', superblob, blob_off)[0] != 0xfade0c02:
                    raise ValueError('CodeDirectory magic mismatch')
                blob_len, = struct.unpack_from('>I', superblob, blob_off + 4)
                if blob_off + blob_len > len(superblob):
                    raise ValueError('CodeDirectory length outside the SuperBlob')
                return hashlib.sha256(superblob[blob_off:blob_off + blob_len]).hexdigest()[:40]
            raise ValueError('no CodeDirectory in the signature')
        at += size
    raise ValueError('no LC_CODE_SIGNATURE')


def collect_bundle(root, prefix):
    root = Path(root)
    files = []
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        rel = path.relative_to(root).as_posix()
        # executables: the bundle main binary (Contents/MacOS/<name>); everything else 0644
        mode = 0o755 if rel.startswith('Contents/MacOS/') else 0o644
        files.append((f'{prefix}/{root.name}/{rel}', mode, path.read_bytes()))
    exe = root.name[:-len('.bundle')] if root.name.endswith('.bundle') else root.name
    if not any(f[0].endswith(f'/Contents/MacOS/{exe}') for f in files):
        raise SystemExit(f'{root}: missing Contents/MacOS/{exe}')
    return files


def collect_dir(prefix, directory):
    directory = Path(directory)
    files = []
    for path in sorted(p for p in directory.rglob('*') if p.is_file()):
        rel = path.relative_to(directory).as_posix()
        mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
        name = f'{prefix}/{rel}' if prefix not in ('', '.') else rel
        files.append((name, mode, path.read_bytes()))
    return files


def pack(files, output):
    files = sorted(files, key=lambda item: item[0])
    names = [f[0] for f in files]
    if len(set(names)) != len(names):
        raise SystemExit('duplicate addon path: ' + ', '.join(sorted({n for n in names if names.count(n) > 1})))
    body = b''
    for name, mode, data in files:
        encoded = name.encode() + b'\0'
        if len(encoded) > 160 or name.startswith('/') or '..' in Path(name).parts:
            raise SystemExit('bad addon path ' + name)
        packed = zlib.compress(data, 9)
        body += ENTRY.pack(len(encoded), mode, len(data), len(packed)) + pad(encoded) + pad(packed)
    blob = MAGIC + struct.pack('<IIQ', len(files), 0, 24 + len(body)) + body
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_bytes(blob)
    return blob


def unpack(blob):
    if blob[:8] != MAGIC or struct.unpack_from('<Q', blob, 16)[0] != len(blob):
        raise ValueError('not an NGPUADD2 blob of the declared length')
    count, = struct.unpack_from('<I', blob, 8)
    at, files = 24, []
    for _ in range(count):
        plen, mode, size, packed = ENTRY.unpack_from(blob, at)
        at += ENTRY.size
        if not 1 < plen <= 160:
            raise ValueError('bad path length')
        name = blob[at:at + plen - 1].decode()
        at += (plen + 7) & ~7
        body = zlib.decompress(blob[at:at + packed])
        if len(body) != size:
            raise ValueError('entry size mismatch: ' + name)
        at += (packed + 7) & ~7
        files.append((name, mode, body))
    if at != len(blob):
        raise ValueError('trailing bytes in addon')
    return files


def build_files(bundle, prefix, publish, adds):
    files = collect_bundle(bundle, prefix)
    if publish:
        # Both markers are required for the macos27 V2 frontend (BRINGUP 2026-12-19).
        files.append((f'{prefix}/NativeAdrenoMetal.publish', 0o644, b'1\n'))
        files.append((f'{prefix}/NativeAdrenoMetalV2.publish', 0o644, b'1\n'))
    for spec in adds:
        name, sep, rest = spec.partition('=')
        if not sep or not rest:
            raise SystemExit('--add expects PREFIX=DIR')
        files += collect_dir(name, rest)
    return files


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        bundle = root / 'NativeAdrenoMetalV2.bundle'
        (bundle / 'Contents/MacOS').mkdir(parents=True)
        (bundle / 'Contents/Resources').mkdir(parents=True)
        (bundle / 'Contents/MacOS/NativeAdrenoMetalV2').write_bytes(b'not-a-real-macho')
        (bundle / 'Contents/Info.plist').write_bytes(b'<plist/>')
        (bundle / 'Contents/Resources/gpu-build.json').write_text('{}')
        extra = root / 'extra'
        (extra / 'bootshim').mkdir(parents=True)
        (extra / 'bootshim/apfs_boot_util').write_bytes(b'x')
        (extra / 'bootshim/apfs_boot_util').chmod(0o755)
        files = build_files(bundle, 'GPUBundles', True, [f'.={extra}'])
        blob = pack(files, root / 'gpuaddon.bin')
        back = unpack(blob)
        assert [(n, m, d) for n, m, d in back] == [(n, m, d) for n, m, d in sorted(files, key=lambda f: f[0])]
        names = [n for n, _, _ in back]
        assert names == ['GPUBundles/NativeAdrenoMetal.publish',
                         'GPUBundles/NativeAdrenoMetalV2.bundle/Contents/Info.plist',
                         'GPUBundles/NativeAdrenoMetalV2.bundle/Contents/MacOS/NativeAdrenoMetalV2',
                         'GPUBundles/NativeAdrenoMetalV2.bundle/Contents/Resources/gpu-build.json',
                         'GPUBundles/NativeAdrenoMetalV2.publish',
                         'bootshim/apfs_boot_util'], names
        modes = {n: m for n, m, _ in back}
        assert modes['GPUBundles/NativeAdrenoMetalV2.bundle/Contents/MacOS/NativeAdrenoMetalV2'] == 0o755
        assert modes['bootshim/apfs_boot_util'] == 0o755
        assert modes['GPUBundles/NativeAdrenoMetal.publish'] == 0o644
        # duplicate path refusal
        dup = list(files) + [('GPUBundles/NativeAdrenoMetal.publish', 0o644, b'1\n')]
        try:
            pack(dup, root / 'dup.bin')
        except SystemExit:
            pass
        else:
            raise AssertionError('duplicate path accepted')
        # truncated blob refusal
        try:
            unpack(blob[:-3])
        except (ValueError, struct.error):
            pass
        else:
            raise AssertionError('truncated blob accepted')
        print('PASS self-test: pack/unpack roundtrip, modes, both publish markers, duplicate/truncated refusal')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--bundle', type=Path, help='NativeAdrenoMetalV2.bundle directory')
    ap.add_argument('--prefix', default='GPUBundles', choices=('GPUBundles', 'addons'))
    ap.add_argument('--publish', action='store_true', help='write both NativeAdrenoMetal.publish and NativeAdrenoMetalV2.publish')
    ap.add_argument('--add', action='append', default=[], metavar='PREFIX=DIR', help='extra files: prefix below install root = directory')
    ap.add_argument('--output', type=Path, help='gpuaddon-macos27.bin output path')
    ap.add_argument('--report', type=Path, help='JSON report path')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.bundle or not args.output:
        ap.error('--bundle and --output are required')
    files = build_files(args.bundle, args.prefix, args.publish, args.add)
    blob = pack(files, args.output)
    entries, cdhashes = [], []
    for name, mode, data in sorted(unpack(blob), key=lambda item: item[0]):
        record = dict(name=name, mode=oct(mode), size=len(data), sha256=hashlib.sha256(data).hexdigest())
        if is_macho(data):
            try:
                record['cdhash'] = cdhash(data)
                cdhashes.append(record['cdhash'])
            except ValueError as exc:
                record['macho_error'] = str(exc)
        entries.append(record)
    report = dict(format='NGPUADD2/2', blob=args.output.name, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest(),
                  entries=entries, cdhashes=sorted(set(cdhashes)), publish_both=args.publish,
                  bundle=args.bundle.name)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + '\n')
    for e in entries:
        print(f"{e['mode']} {e['size']:>10} {e['name']}" + (f"  cdhash={e['cdhash']}" if 'cdhash' in e else ''))
    print(f'{args.output}: {len(entries)} files, {len(blob)} bytes, sha256 {report["sha256"]}')
    print('CDHashes:', ' '.join(report['cdhashes']))
    if not cdhashes:
        raise SystemExit('no Mach-O executable in the addon -> owner trust would have nothing to trust')


if __name__ == '__main__':
    main()
