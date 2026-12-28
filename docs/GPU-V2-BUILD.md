# GPU V2/V3 addon build (branch `gpu-v2`, draft — not dispatched)

Offline-prepared pipeline for the NativeMetal **V3/V2** (`NativeAdrenoMetalV2`) macOS 27.3 GPU addon.
Does not change the successful 4K kernel (`c6f87a5`) or the R4 root/Data candidates; R1 pins
`ci/intel-upstream` at `57bfca1` and is unaffected.

## Files
- `scripts/build-nativemetal-v2.py`, `scripts/rust-pac-rewrite.py` — byte-identical copies of upstream
  `TongHuaQWQ/UniXNU-uke-macOS@main` (`e30f9b9b90`).
- `scripts/build-v2-addon.py` — V2 packer: `NativeAdrenoMetalV2.bundle` (incl. full
  `_CodeSignature/CodeResources`) + BOTH publish markers (`NativeAdrenoMetal.publish`,
  `NativeAdrenoMetalV2.publish`) + runtime extras (`bootshim/apfs_boot_util`, `bin/unixnu-absentd`,
  User Template `.skipbuddy`, two LaunchDaemon plists, `test/share/manual-session`); NGPUADD2; reports
  per-file SHA-256 and Mach-O CDHashes (CodeDirectory SHA-256 truncated to 20 B; validated against the
  old 24d1597 artifact's `trust.json`). `--self-test` offline.
- `.github/workflows/build-gpu-v2-addon.yml` — the **Codex-reviewed revision**
  (`Documents/Codex-Parallel/gpu-v3-review/gpu-v2.review.yml`, sha256 `22018e52…`):
  - `workflow_dispatch` only, input `approved_export` (must be true), job gate
    `github.repository == 'Henry-stu/UniXNU-uke-macOS' && inputs.approved_export && run_attempt == '1'`;
  - checks out the device repo at **`987a20808527cbe96d0921e13d834ad5f3a8be6d`** (builder/packer) and
    core `UniXNU/UniXNU@0251c95b…`; NativeMetal `cb282cf…`; Mesa `85fda3b3…` (from `manifests/mesa_pin.json`);
  - deps: llvm/ninja/bison/flex/**glslang**, venv with meson/mako/pyyaml/**packaging** (Python 3.15
    venv lacked packaging/distutils on upstream run `52235959261`);
  - builds bundle, then re-signs the whole bundle (`codesign --force --sign - --pagesize 4096 ...`),
    verifies strictly, requires `Contents/_CodeSignature/CodeResources`, recomputes sha256;
  - assembles 12 entries (4 bundle files incl. CodeResources + 2 publish markers + 6 runtime files),
    fixes the icon-cache plist to `NativeAdrenoMetalV2.bundle/`, runs the packer self-test;
  - validates the executable set is exactly {NativeAdrenoMetalV2, apfs_boot_util, unixnu-absentd},
    `codesign --verify --strict`, CDHash == report, page size 4096, 3 unique CDHashes, 12 entries,
    addon size ≤ 29,821,277 − 4096 − 100 B;
  - collects license notices (`NativeMetal`, `UniXNU`, `UniXNU-uke` LICENSEs + Mesa license files) and
    uploads **only** `gpuaddon-macos27.bin`, `addon-report.json`, `notices/` (1-day retention).
    **No Apple trust caches, no owner-trust bundle, no bundle artifact are uploaded.**

## Dispatch (requires user approval; main must not be changed without it)
GitHub only lets `workflow_dispatch` run a workflow that exists on the **default branch**. Two options:
1. **Minimal main change**: merge branch `gpu-workflow-main` (fork `main` + this one workflow file only;
   no device-code change) → `gh workflow run build-gpu-v2-addon.yml -R Henry-stu/UniXNU-uke-macOS --ref main -f approved_export=true`.
   The workflow's device checkout is pinned to `987a208…`, so the rest of `main` is not used.
2. **Standalone build repo** (no main change): create a new public repo (e.g. `Henry-stu/uke-gpu-v2-build`)
   whose `main` holds the standalone variant (`Documents/gpu-v3-build/build-gpu-v2-addon.standalone.yml`,
   with the repository gate changed and the device checkout given `repository: Henry-stu/UniXNU-uke-macOS`),
   then dispatch `--ref main -f approved_export=true`.

Public build = standard macOS runner is free for public repositories; artifact is small (~4–5 MiB addon).
**Wait for the user's explicit GPU-public-release/dispatch approval before either.**

## After the artifact (local only; no Apple inputs leave the PC)
1. Download `uke-gpu-v2-addon`; unpack to a fresh local dir (e.g. `D:\XiaomiPad7-macOS\BuildOutput\desktop\run-<id>\`).
2. Inspect: `python3 -B Documents\Codex-Parallel\gpu-v3-review\verify_gpu.py <dir>` (read-only; checks
   structure, 12 files, signatures/resource slots/CDHashes, build identity pins, report identity, budget).
3. After independent digest review: `python3 -B ...\verify_gpu.py <dir> --sha256 <reviewed addon sha> --out <new local path>\owner-trust.bundle`
   → builds the 4-module bundle from local `apple-trust-26C5035r.bundle` (3 Apple modules unchanged +
   one owner module with the 3 CDHashes). Never pass `--trust-cache` together with `--owner-trust-cache`.
4. Build `payload-desktop` / `vendor_boot-desktop` locally with `--gpu-addon` + `--owner-trust-cache`,
   args = R4 daily (`rootinit` default `xnu` entry) with only `gpu-metal=1`→`gpu-metal=2` (keep
   `gpu-addon=1`, `dpu-scanout=2`, `apfs-boot-shim=1`; no `data-reset`). 80 MiB payload is expected to
   fit (conservative headroom 29,821,277 B; old-V2 addon drill 3.45 MB). Expansion only if measured
   larger: `Documents/PAYLOAD_EXPANSION_PLAN_DSH.md`. Do not overwrite accepted candidates.

See `Documents/GPU_V2_RESEARCH_DSH.md` for ABI evidence, size math, license/publication scope and open
questions; `Documents/ROOT_DEPLOY_PLAYBOOK_DSH.md` for acceptance/R5; `Documents/gpu-v3-build/README.md`
for the review summary & dispatch options.
