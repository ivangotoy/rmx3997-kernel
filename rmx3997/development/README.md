# RMX3997 development interface status

The current build (`../ci/build.sh` with `../config/production.config`) and
installation are described in the [repository README](../../README.md).
Development deliveries up to E: [delivery-provenance.json](../delivery-provenance.json).

| Interface | Status |
| --- | --- |
| `prepare-stage.py`, `prepare-kmi-whitelist.py`, `flatten_symbol_list` | Historical config preparation; `../ci/build.sh` uses `../config/production.config` and its symbol list directly. `test-kmi-whitelist.py` still exercises `prepare-kmi-whitelist.py`. |
| `resource-guard.py`, `resource_guard.py` | Current memory guard: `../ci/build.sh` runs the kernel build under `resource-guard.py`, which uses the `resource_guard.py` supervisor. |
| `build-stage.py` | Historical guarded build launcher; its prior execution is evidence for the frozen candidate only. |
| `test-kmi-whitelist.py` | Targeted whitelist producer/consumer regression; not kernel build or phone proof. |
| `test-resource-guard.py`, `test-provider.py`, `test-provider-kcompress.py` | Self-contained regressions of the guard supervisor and the provider zram/kcompress function bodies (host shim); run with `--output NEW_DIR` and a disk-backed `TMPDIR`. |
| Retired tests | The other `test-*.py` scripts were removed on 2026-11-14: they needed fixture trees of an earlier build host or checked source that later upstream updates replaced. They remain in git history. |
| `package-oem-candidate.py` | Current shared inspect/package functions: the release ZIP is stock WildKernels AnyKernel3 at the `anykernel3` pin of `../ci/upstreams.json`, unmodified, plus the Image. The RMX installer adaptation (`wk-anykernel/`) was removed and remains in git history. |
| `bakasu-susfs.config`, `features.config`, any local `full-feature-oem.config` | Historical seeds/experimental feature selections; not current validated production configuration. |
| `prepare-core-delivery.py`, `delivery-core/`, `config-parity-inventory*`, `inventory.py`, `retained-artifact-check.json` | Earlier baseline snapshots/inventories; artifact identities and assumptions are historical. |
| `full-feature-*`, `run-target.py` and every file here that no other row names | Historical feature investigation/test interfaces; no claim that their full feature inventory is enabled or currently accepted. |
| `package-provider-candidate.py`, `installer-ufs-run.py`, `../provider/`, provider guest tests and installer repair notes | Retired replacement-provider delivery and checkpoint transaction; not the OEM-preserving production installer. |
| `test-wk-anykernel-guest.py`, `wk-anykernel-guest-*`, `wk-anykernel-write-error-tests.sh` where locally retained | Historical installer validation fixtures. Their existence/setup is not a new execution or current phone confirmation. |

Unpublished local experiments may be present in an existing developer checkout.
They are not dependencies of the current config/installer path. Old absolute
paths and recorded commands are provenance for their original workspaces;
they do not establish a reproducible relocated build. Build with
`../ci/build.sh`; its host inputs are pinned in `../ci/host-inputs.json`.
