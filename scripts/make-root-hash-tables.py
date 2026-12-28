#!/usr/bin/env python3
"""Rebuild the signed root-policy block hash tables (`hashes.bin`) from the decrypted raw disk images.

Each window's table is the SHA-256 of every 4096-byte block of the *raw bytes the userdata image writes*
(not the DMG container and not a mounted file tree), concatenated in order (kits/VerifiedRoot/tools/
manifest.py:29-47). The table SHA-256 must equal the `table_hash` inside that window's committed
544-byte signed header, and the image SHA-256 must equal the header's `image_hash` and verification.json.
No private key and no re-signing is involved: the signed headers stay as committed.

Usage (run from the core checkout, so `unixnu` is importable, or pass --core):
  python3 ../UniXNU-uke/scripts/make-root-hash-tables.py \
      --ipsw-dir out/ipsw/26C5035r \
      --policies ../UniXNU-uke/scripts/policies/26C5035r \
      --out-tree out/uke/macos-27.3-uke/uke-macos/tree

  --raw-dir DIR   read <DIR>/<NAME>.img raw files instead of DMG/ipsw members (for local drills)
  --self-test     no inputs needed: build tiny synthetic images/headers and run pass/fail cases
"""
import argparse
import dataclasses
import hashlib
import json
import struct
import sys
import tempfile
from pathlib import Path

MIB = 1 << 20
BLOCK = 4096
WINDOWS = (('OS', 'OS'), ('SystemOS', 'Cryptex1,SystemOS'), ('App', 'Cryptex1,AppOS'))
HEADER_MAGIC = b'VROOT01\0'


@dataclasses.dataclass
class Expect:
    name: str
    size: int
    blocks: int
    image_sha: str
    table_sha: str
    volume_uuid: str


def parse_header(blob):
    magic, ver, hlen, bs, flags, size, count, vol, image, table, anchor, gen = struct.unpack_from(
        '<8s4I2Q16s32s32s32sQ', blob)
    if (magic, ver, hlen, bs, flags, gen) != (HEADER_MAGIC, 1, 160, 4096, 0, 1):
        raise ValueError(f'unexpected header fields {magic!r} ver={ver} hlen={hlen} bs={bs} flags={flags} gen={gen}')
    return dict(size=size, blocks=count, image_sha=image.hex(), table_sha=table.hex(),
                volume_uuid=str(__import__('uuid').UUID(bytes=vol)).upper(), anchor_sha=anchor.hex())


def expect_for(policies, name, verify_verification=True, header_override=None):
    pdir = Path(policies) / name
    header = pdir / 'manifest.header.bin'
    blob = header_override if header_override is not None else header.read_bytes()
    if len(blob) != 544:
        raise ValueError(f'{header}: expected the 544-byte signed header')
    h = parse_header(blob[:160])
    exp = Expect(name, h['size'], h['blocks'], h['image_sha'], h['table_sha'], h['volume_uuid'])
    if exp.blocks * BLOCK != exp.size:
        raise ValueError(f'{name}: header count*4096 != image bytes')
    if verify_verification and not header_override:
        meta = json.loads((pdir / 'verification.json').read_text())
        if meta['image_bytes'] != exp.size or meta['blocks_verified'] != exp.blocks:
            raise ValueError(f'{name}: verification.json size/count differ from the signed header')
        if meta['image_sha256'] != exp.image_sha:
            raise ValueError(f'{name}: verification.json image sha differs from the signed header')
        if meta['volume_uuid'].upper() != exp.volume_uuid:
            raise ValueError(f'{name}: verification.json uuid differs from the signed header')
        key = pdir / 'trusted-key.bin'
        if key.is_file() and hashlib.sha256(key.read_bytes()).hexdigest() != h['anchor_sha']:
            raise ValueError(f'{name}: trusted-key.bin sha differs from the header anchor')
    return exp


def table_for_stream(stream, size, expect, progress=None):
    """Hash a raw byte stream block by block; returns (table bytes, image sha, table sha)."""
    image = hashlib.sha256()
    table = hashlib.sha256()
    parts = []
    remaining = size
    count = 0
    while remaining:
        data = stream.read(min(BLOCK, remaining))
        if len(data) != min(BLOCK, remaining):
            raise ValueError(f'{expect.name}: short raw read at block {count} ({len(data)} bytes)')
        digest = hashlib.sha256(data).digest()
        image.update(data)
        table.update(digest)
        parts.append(digest)
        remaining -= len(data)
        count += 1
        if progress and count % 65536 == 0:
            progress(expect.name, count, expect.blocks)
    if stream.read(1):
        raise ValueError(f'{expect.name}: stream is longer than the declared {size} bytes')
    if count != expect.blocks:
        raise ValueError(f'{expect.name}: hashed {count} blocks, header says {expect.blocks}')
    if image.hexdigest() != expect.image_sha:
        raise ValueError(f'{expect.name}: raw image sha256 {image.hexdigest()} != signed image_hash {expect.image_sha}')
    table_bytes = b''.join(parts)
    if len(table_bytes) != expect.blocks * 32:
        raise ValueError(f'{expect.name}: table size {len(table_bytes)} != {expect.blocks * 32}')
    if table.hexdigest() != expect.table_sha:
        raise ValueError(f'{expect.name}: table sha256 {table.hexdigest()} != signed table_hash {expect.table_sha}')
    return table_bytes, image.hexdigest(), table.hexdigest()


def _raw_streams(raw_dir, windows):
    raw_dir = Path(raw_dir)
    out = {}
    for name, _component in windows:
        path = raw_dir / f'{name}.img'
        if not path.is_file():
            raise FileNotFoundError(f'{path}: raw image missing (--raw-dir mode)')
        out[name] = path
    return out


class _FileStream:
    """Minimal context manager over a raw image path."""
    def __init__(self, path):
        self.path = path
        self.fh = None

    def __enter__(self):
        self.fh = open(self.path, 'rb')
        return self.fh

    def __exit__(self, *exc):
        self.fh.close()


def _dmg_sources(ipsw_dir, windows, core):
    """Resolve decrypted DMG paths for each component from ipsw records; verify record sha."""
    ipsw_dir = Path(ipsw_dir)
    by_component = {}
    for record in sorted(ipsw_dir.glob('*.json')):
        try:
            meta = json.loads(record.read_text())
        except Exception:
            continue
        comp = meta.get('component')
        if comp:
            by_component[comp] = (record, meta)
    sources = {}
    for name, component in windows:
        if component not in by_component:
            raise FileNotFoundError(f'{ipsw_dir}: no fetched member record for component {component!r} ({name})')
        record, meta = by_component[component]
        stem = record.name[:-len('.json')]
        # AEA members: the fetch record is "<name>.dmg.aea.json" (component, aea size/sha) and the
        # decrypted image is "<name>.dmg" (+ its "<name>.dmg.json" record written by decrypt_aea).
        # Non-AEA members (Cryptex1,AppOS) are recorded directly as "<name>.dmg.json".
        dmg = ipsw_dir / (stem[:-len('.aea')] if stem.endswith('.aea') else stem)
        if not dmg.is_file() or dmg.suffix.lower() != '.dmg':
            raise FileNotFoundError(
                f'{ipsw_dir}: component {component!r} is recorded in {record.name} but the decrypted disk '
                f'image {dmg} is missing (fetch + decrypt: unixnu ipsw fetch {component}, then decrypt_aea)')
        plain_record = dmg.with_suffix(dmg.suffix + '.json')
        if plain_record.is_file():
            plain_meta = json.loads(plain_record.read_text())
            expected = plain_meta.get('sha256')
            if expected and hashlib.sha256(dmg.read_bytes()).hexdigest() != expected:
                raise ValueError(f'{dmg}: sha256 differs from its decrypted record {plain_record.name}')
        elif meta.get('sha256') and not stem.endswith('.aea'):
            if hashlib.sha256(dmg.read_bytes()).hexdigest() != meta['sha256']:
                raise ValueError(f'{dmg}: sha256 differs from its fetch record {record.name}')
        else:
            raise FileNotFoundError(f'{dmg}: missing decryption record {plain_record.name} (not decrypted yet?)')
        sources[name] = dmg
    return sources


def _open_dmg(dmg, core):
    """Return (size, context-manager yielding a raw block stream) using the core's udif/hdiutil helper."""
    if core is None:
        raise SystemExit('--core DIR is needed to decode DMG images (the UniXNU/scripts directory)')
    sys.path.insert(0, str(Path(core).resolve()))
    from unixnu import userdata  # noqa: E402
    size = userdata.image_size(dmg)
    return size, _Blocks(userdata, dmg, size)


class _Blocks:
    def __init__(self, userdata, dmg, size):
        self.userdata, self.dmg, self.size = userdata, dmg, size
        self.blocks = None

    def __enter__(self):
        self.blocks = self.userdata.disk_blocks(self.dmg, self.size)
        return _ChunkStream(self.blocks)

    def __exit__(self, *exc):
        if self.blocks is not None:
            self.blocks.close()


class _ChunkStream:
    """Adapts userdata.disk_blocks() chunks to a read(n) stream of 4096-byte blocks."""
    def __init__(self, blocks):
        self.blocks = blocks
        self.buf = b''

    def read(self, n):
        while len(self.buf) < n:
            try:
                chunk = next(self.blocks)
            except StopIteration:
                break
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


def run(ipsw_dir=None, raw_dir=None, policies=None, out_tree=None, core=None, windows=WINDOWS, log=print):
    results = []
    for name, component in windows:
        expect = expect_for(policies, name)
        log(f'{name}: signed header expects image {expect.size} B ({expect.blocks} blocks), '
            f'image sha {expect.image_sha}, table sha {expect.table_sha}')
        if raw_dir:
            path = Path(raw_dir) / f'{name}.img'
            if not path.is_file():
                raise FileNotFoundError(f'{path}: raw image missing')
            if path.stat().st_size != expect.size:
                raise ValueError(f'{path}: size {path.stat().st_size} != signed {expect.size}')
            with _FileStream(path) as stream:
                table, image_sha, table_sha = table_for_stream(stream, expect.size, expect)
            digest_pair = (image_sha, table_sha, path)
        else:
            dmg = _dmg_sources(ipsw_dir, [(name, component)], None)[name]
            size, ctxmgr = _open_dmg(dmg, core)
            if size != expect.size:
                raise ValueError(f'{dmg}: raw disk size {size} != signed image size {expect.size}')
            with ctxmgr as stream:
                table, image_sha, table_sha = table_for_stream(stream, expect.size, expect)
            digest_pair = (image_sha, table_sha, dmg)
        log(f'{name}: PASS image {digest_pair[0]} table {digest_pair[1]} ({len(table)} B)')
        target = None
        if out_tree:
            target = Path(out_tree) / 'scripts/policies' / Path(policies).name / name / 'hashes.bin'
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(table)
            log(f'{name}: wrote {target}')
        results.append(dict(name=name, component=component, size=expect.size, blocks=expect.blocks,
                            image_sha256=digest_pair[0], table_sha256=digest_pair[1],
                            table_bytes=len(table), table=str(target) if target else None,
                            source=str(digest_pair[2])))
    return results


# ---------------------------------------------------------------------------------------------
# self-test: no real images needed; builds tiny raw images, signed-header-shaped blobs and
# verification records in a temp directory, then exercises the pass and refusal paths.
def self_test():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        policies, raws, tree = root / 'policies', root / 'raw', root / 'tree'
        for name, comp in WINDOWS:
            raw = bytes([(i * 37 + len(name)) & 0xff for i in range(4096 * (2 + len(name)))])
            (raws).mkdir(parents=True, exist_ok=True)
            (raws / f'{name}.img').write_bytes(raw)
            table = b''.join(hashlib.sha256(raw[i:i + 4096]).digest() for i in range(0, len(raw), 4096))
            d = policies / name
            d.mkdir(parents=True, exist_ok=True)
            (d / 'hashes.bin').write_bytes(table)
            header = struct.pack('<8s4I2Q16s32s32s32sQ', b'VROOT01\0', 1, 160, 4096, 0, len(raw),
                                 len(raw) // 4096, bytes(16), hashlib.sha256(raw).digest(),
                                 hashlib.sha256(table).digest(), bytes(32), 1)
            (d / 'manifest.header.bin').write_bytes(header + b'\0' * 384)
            (d / 'verification.json').write_text(json.dumps(dict(
                image_bytes=len(raw), blocks_verified=len(raw) // 4096,
                image_sha256=hashlib.sha256(raw).hexdigest(),
                volume_uuid='00000000-0000-0000-0000-000000000000')))
        got = run(raw_dir=raws, policies=policies, out_tree=tree, log=lambda *a: None)
        assert [g['name'] for g in got] == ['OS', 'SystemOS', 'App']
        for name, _ in WINDOWS:
            a = (policies / name / 'hashes.bin').read_bytes()
            b = (tree / 'scripts/policies/policies' / name / 'hashes.bin').read_bytes()
            assert a == b, name
        print(f'PASS self-test: rebuilt {sum(g["table_bytes"] for g in got)} table bytes for 3 synthetic windows')

        def expect_fail(label, mutate):
            backup = {p: p.read_bytes() for p in raws.glob('*.img')}
            mutate()
            try:
                run(raw_dir=raws, policies=policies, log=lambda *a: None)
            except (ValueError, FileNotFoundError, struct.error) as exc:
                print(f'PASS self-test refused {label}: {exc}')
            else:
                raise AssertionError(f'self-test accepted {label}')
            finally:
                for p, b in backup.items():
                    p.write_bytes(b)

        def flip_raw():
            p = raws / 'OS.img'
            b = bytearray(p.read_bytes()); b[5000] ^= 1; p.write_bytes(b)

        def flip_table():
            p = policies / 'SystemOS' / 'manifest.header.bin'
            b = bytearray(p.read_bytes()); b[88] ^= 1; p.write_bytes(b)

        def wrong_verification():
            p = policies / 'App' / 'verification.json'
            m = json.loads(p.read_text()); m['image_sha256'] = '0' * 64; p.write_text(json.dumps(m))

        expect_fail('flipped raw block', flip_raw)
        # header table_hash mutation: has to be restored separately from the raw backup
        hdr = policies / 'SystemOS' / 'manifest.header.bin'
        hb = hdr.read_bytes()
        try:
            flip_table()
            try:
                run(raw_dir=raws, policies=policies, log=lambda *a: None)
            except ValueError as exc:
                print(f'PASS self-test refused mutated table_hash: {exc}')
            else:
                raise AssertionError('self-test accepted mutated table_hash')
        finally:
            hdr.write_bytes(hb)
        vf = policies / 'App' / 'verification.json'
        vb = vf.read_text()
        try:
            wrong_verification()
            try:
                run(raw_dir=raws, policies=policies, log=lambda *a: None)
            except ValueError as exc:
                print(f'PASS self-test refused mismatched verification.json: {exc}')
            else:
                raise AssertionError('self-test accepted mismatched verification.json')
        finally:
            vf.write_text(vb)
        print('PASS self-test: synthetic drill complete')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ipsw-dir', type=Path, help='decrypted ipsw cache, e.g. out/ipsw/26C5035r')
    ap.add_argument('--raw-dir', type=Path, help='raw <NAME>.img files instead of DMGs (drill mode)')
    ap.add_argument('--policies', type=Path, help='device scripts/policies/26C5035r directory')
    ap.add_argument('--out-tree', type=Path, help='work tree: writes <out-tree>/scripts/policies/<build>/<NAME>/hashes.bin')
    ap.add_argument('--core', type=Path, help='UniXNU/scripts directory (needed to decode DMGs)')
    ap.add_argument('--json', type=Path, help='write a machine-readable result')
    ap.add_argument('--self-test', action='store_true', help='run the synthetic self-test and exit')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.policies or (not args.ipsw_dir and not args.raw_dir) or not args.out_tree:
        ap.error('--policies, --out-tree and one of --ipsw-dir / --raw-dir are required')
    results = run(ipsw_dir=args.ipsw_dir, raw_dir=args.raw_dir, policies=args.policies,
                  out_tree=args.out_tree, core=args.core)
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + '\n')
    print('OK: all three tables rebuilt and verified against the signed headers')


if __name__ == '__main__':
    main()
