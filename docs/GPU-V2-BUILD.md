# GPU V2/V3 addon build (branch `gpu-v2`, draft — not dispatched)

This branch adds the offline-prepared pipeline for the NativeMetal **V3/V2** (`NativeAdrenoMetalV2`)
macOS 27.3 GPU addon. It does not change the successful 4K kernel (`c6f87a5`) or the R4 root/Data
candidates. The R1 private workflow pins `ci/intel-upstream` at `57bfca1` and is unaffected.

Files:
- `scripts/build-nativemetal-v2.py`, `scripts/rust-pac-rewrite.py` — byte-identical copies of
  upstream `TongHuaQWQ/UniXNU-uke-macOS@main` (`e30f9b9b90`).
- `scripts/build-v2-addon.py` — new V2 packer: `NativeAdrenoMetalV2.bundle` + BOTH publish markers
  (`GPUBundles/NativeAdrenoMetal.publish`, `GPUBundles/NativeAdrenoMetalV2.publish`) + extra runtime
  files (`--add PREFIX=DIR`), NGPUADD2 format; reports per-file SHA-256 and Mach-O CDHashes
  (CodeDirectory SHA-256, truncated to 20 bytes; validated against the old 24d1597 artifact's
  `trust.json`). `--self-test` offline.
- `.github/workflows/build-gpu-v2-addon.yml` — `workflow_dispatch`-only draft: fetches NativeMetal
  `cb282cfd175ce384c942bd58f9ee652d96912f72` (v3; override inputs for `211c5f8`/`9ab2d5af`) and Mesa
  `85fda3b36405bcaea8bffc64aa4f2651dc90770d`; builds the bundle (upstream script); assembles the boot
  shim (`apfs_boot_util`), `unixnu-absentd`, User Template `.skipbuddy`, two LaunchDaemon jobs and
  `test/share/manual-session`; packs `gpuaddon-macos27.bin`; fetches the three IPSW trust caches
  (pins `6bc49e0d…`, `613d7972…`, `ec5028bf…`), bundles them (`002db2e6…` expected), appends one owner
  module with the addon CDHashes (`owner-trust.bundle`, 4 modules), and runs a `ValidTrustCaches`-like
  structural check. Uploads `uke-gpu-v2-addon` (addon, bundle, owner-trust.bundle, reports; 14 days).

Run (only after review/approval; public runner is free for public repositories):
`gh workflow run build-gpu-v2-addon.yml -R Henry-stu/UniXNU-uke-macOS --ref gpu-v2`

Then build `payload-desktop`/`vendor_boot-desktop` locally with `--gpu-addon` + `--owner-trust-cache`
(and `--kernel-arg gpu-metal=2`), per `Documents/GPU_V2_RESEARCH_DSH.md` §5 and
`Documents/PAYLOAD_EXPANSION_PLAN_DSH.md` (expansion only if the addon exceeds the 29,823,937 B
80 MiB payload headroom). See `Documents/GPU_V2_RESEARCH_DSH.md` for ABI findings, size math and
open questions for Codex.
