# realme 12x 5G (RMX3997, EU) kernel - Linux 5.15.227

Custom GKI-compatible kernel source for the **realme 12x 5G**, model RMX3997,
EU variant (build RMX3997_16.0.5.1300(EX01)), MediaTek Dimensity 6100+
(MT6835). The kernel follows AOSP `android13-5.15-lts`, the GKI branch this
device ships, plus the security fixes of `android13-5.15` that have not
reached the LTS branch yet, with the stock vendor modules kept loadable. Builds and releases
come from Forgejo Actions; see Releases for downloads.

> **Original repository:** https://git.digtvbg.com/ivangotoy/rmx3997-kernel (Forgejo).
> Development, CI and releases happen there.
>
> **GitHub mirror:** https://github.com/ivangotoy/rmx3997-kernel is a read-only copy,
> synced automatically from the original. Changes pushed there are overwritten.
> Releases are copied to GitHub automatically: the same ZIP, checksum and
> signature files as on Forgejo.

## Status

| | |
| --- | --- |
| Device | realme 12x 5G, RMX3997, EU variant (EX01), Dimensity 6100+ (MT6835) |
| Device ROM | RMX3997_16.0.5.1300(EX01) |
| Kernel | Linux 5.15.227, Android13-5.15 GKI KMI8 |
| Compiler | kernel.org LLVM 18.1.8 (ClangBuiltLinux clang, LLVM `3b5b5c1e`), Full LTO, strict CFI |
| Default TCP congestion control | `bbr3` (BBRv3 backport); upstream `bbr` still available |
| Metamodule support | NoMount protocol 24 (metamodule versionCode 1335) |

## Features

The same feature set as the owner's GKI 5.10 and 6.6 kernels, from the same
sources, except where the stock vendor modules of this device rule it out:

| Feature | What it is |
|---|---|
| Kernel base | AOSP android13-5.15-lts plus the android13-5.15 security branch, KMI 8, 4 KiB pages; the exact commits are pinned in `rmx3997/ci/upstreams.json`. |
| BakaSU | Kernel-based root support from the `ivangotoy/BakaSU` fork; use BakaSU Manager. |
| SUSFS | Kernel hooks for root hiding. |
| NoMount v2 | Built-in VFS path redirection. |
| Baseband Guard | Restricts access to baseband interfaces. |
| DroidSpaces | Container support: SysV IPC in `task_struct` KABI slots 1-3 (DroidSpaces' own 1_2_3 variant; the GKI kernels use slots 6-8, which the OEM security guard writes on this device) and the DroidSpaces namespace and cgroup configs. |
| NTSync | Fast Windows-compatible synchronization primitives; `/dev/ntsync` is usable by apps. |
| FUSE-BPF | BPF-backed FUSE redirection and passthrough support. |
| BBRv3 | Default TCP congestion control, from WildKernels/kernel_patches with the GKI kernels' per-socket ctx ownership and flag-dispatched loss hook. |
| WireGuard | Built-in WireGuard VPN support. |
| AmneziaWG | Built-in AmneziaWG next to WireGuard. |
| nftables | Built-in nf_tables (inet, IPv4, IPv6, ARP, netdev and bridge families; NAT, conntrack, FIB, TPROXY, `nft_compat`). `struct net` and the other stock structs keep their layout. |
| Advanced networking | IPSet, netfilter extras, IPv6 NAT and MASQUERADE, REJECT, TTL/hop-limit, MACVLAN, FQ, FQ-CoDel, CAKE, PIE and FQ-PIE; BIC, CUBIC, Westwood and HTCP besides BBR and BBRv3. |
| CIFS | SMB network filesystems with xattr and POSIX support. |
| NFSv4 client | NFS 4.0, 4.1 and 4.2 client built in (no NFS server, no NFSv2/v3). |
| Namespaces | User, PID, IPC and related namespaces. Creating a user namespace requires CAP_SYS_ADMIN. |
| OverlayFS | Layered filesystem support. |
| BTF and tracing | BTF, kallsyms, kprobes, uprobes, and BPF events. |
| RCU lazy | Lazy RCU callback batching, built in (`CONFIG_RCU_LAZY=y`) but off by default as in the GKI defconfig (`CONFIG_RCU_LAZY_DEFAULT_OFF=y`); enable it with the boot parameter `rcutree.enable_rcu_lazy=1` on CPUs whose callbacks are offloaded (`rcu_nocbs`). |
| MGLRU | Multi-generational LRU page reclaim, built in and enabled by default (`CONFIG_LRU_GEN=y`, `CONFIG_LRU_GEN_ENABLED=y`), as in the GKI 6.6 kernel. |
| ARM64 optimizations | Memory prefetch and 16-byte clear-page alignment. |
| Full LTO | Full Clang LTO, kernel.org LLVM 18.1.8 (the same compiler as the GKI 6.6 kernel). |

Not built: ZRAM multi-compression (`CONFIG_ZRAM_MULTI_COMP`). Linux 5.15 has
no such option (the GKI 6.6 kernel gets it from 6.6), and on this device ZRAM
is the realme `oplus_bsp_hybridswap_zram` vendor module, not the kernel's
zram driver.

**Root and security tooling**

- BakaSU (KernelSU fork) built in from the `ivangotoy/BakaSU` fork, SUSFS `9817513a` (v2.4.0)
- NoMount on the upstream track (owner fork `ivangotoy/nomount` `main`), protocol 24
- Baseband Guard built in
- CFI enforced for both kernel and OEM modules, stack protector strong
- MGLRU built in and enabled by default

**Namespaces and containers**

- User, IPC, PID, UTS, network and cgroup namespaces; creating a user
  namespace requires CAP_SYS_ADMIN, so root container launchers keep
  working while unprivileged processes cannot create one
- SYSVIPC, POSIX_MQUEUE, OverlayFS, FUSE
- NTSync, with `/dev/ntsync` usable by apps (mode 0666, `gpu_device` SELinux
  label, applied by the driver once the device node exists)
- DEVTMPFS built in and deliberately not auto-mounted
- CFS_BANDWIDTH and CGROUP_PIDS stay disabled by design

**Filesystems and storage**

- F2FS (OEM appboost and compression kept), ext4, EROFS, CIFS/SMB3
- NFS client, versions 4.0, 4.1 and 4.2 (no NFS server, no NFSv2/v3)
- TMPFS xattr and POSIX ACLs
- ISO9660, Joliet and UDF, so ISO images can be mounted on the phone
- The phone as USB drive or CD/DVD drive (configfs mass storage): a CD-ROM
  image over 2.2 GB is shown as a DVD instead of being cut; `forced_eject`
- USB serial built in: FTDI, CP210x, CH341 (`/dev/ttyUSB*`) and CDC-ACM (`/dev/ttyACM*`)
- Original realme ZRAM and HybridSwap modules untouched
- memfd ashmem compatibility shim

**Networking**

- nftables built in (inet, IPv4, IPv6, ARP, bridge, netdev families, NAT,
  conntrack, FIB, TPROXY, `nft_compat` for iptables-nft)
- IPv6 NAT, MASQUERADE and hop-limit matching, ipset, xt set/LOG/recent, TTL target
- CAKE, PIE, FQ-PIE, CONNMARK
- BBRv3 (default), BBR, BIC, Westwood, HTCP, Cubic, Reno
- BBRv3 per-socket context ownership: a cloned socket never uses or frees
  its parent's BBRv3 state, and the BBRv3 loss hook is dispatched by a
  congestion-control flag instead of a name compare
- WireGuard and AmneziaWG (both built in), TUN, MACVLAN

**Compatibility constraints that are deliberate**

- `task_struct` SysV IPC state uses KABI reserve slots 1-3 only. The OEM
  security guard writes slots 4-8 on every syscall, so they stay untouched.
  AOSP's `user_dumpable` flag, which upstream keeps in slot 1, lives in the
  task bitfield instead; layout and symbol CRCs are unchanged
- Binder descriptors are allocated as on the shipped kernel: the OEM
  `oplus_binder_strategy` hooks stay in charge and the upstream descriptor
  bitmap is not used, because it cannot see OEM-allocated descriptors
- `struct net` keeps the stock layout with nftables enabled: the nf_tables
  generation cursor lives in per-netns nf_tables data instead of `struct net`
- The memfd ashmem shim, dropped upstream, is kept because the shipped
  configuration enables it
- The Oplus guard modules (`oplus_security_guard` and companions) and
  `oplus_bsp_sched_assist` are retained and load unchanged under a Clang 18
  kernel built for them
- CFS bandwidth control and cgroup PIDs are off; enabling them is not a
  supported configuration

## Building

`rmx3997/config/production.config` is the configuration; `olddefconfig` must
reproduce it byte for byte. `rmx3997/ci/build.sh STAGE` is the build: kernel.org
LLVM 18.1.8 clang with LLD, Full LTO, `-j16` inside a systemd scope (MemoryHigh 12G,
MemoryMax 16G) under a resource guard that aborts before host memory runs out.
`make` itself runs in a bubblewrap sandbox (`rmx3997/ci/sandbox.sh`): only
`/usr`, `/etc`, the source tree with the Git object stores it borrows from,
the toolchain inputs (read-only) and the
build output directories (writable) exist inside; the home directory and its
credentials and keys, the docker and D-Bus sockets, the network and other
processes are not reachable, and the environment holds only the build
variables.

The toolchain, pahole, the whole host Clang r450784e, NDK r23 sysroot and
kernel-build-tools trees (every file and symlink below them), the stock OEM
module corpus and stock BTF used for the ABI checks, the boot image layout
template and `avbtool` are host-local inputs pinned in
`rmx3997/ci/host-inputs.json`;
they are not in the repository, so a bare clone is not a complete build
environment.

## Installing

The release ZIP is stock [WildKernels AnyKernel3](https://github.com/WildKernels/AnyKernel3)
at the `anykernel3` pin of `rmx3997/ci/upstreams.json`, unmodified, plus the
`Image` and `rmx3997-provenance.json`, packaged the same way as the GKI kernels.
Flash it like any AnyKernel3 ZIP. It splits the boot partition of the active
slot, repacks it with the new `Image` (ramdisk, DT and header kept) and writes
it back; `init_boot` and `vendor_boot` are not touched. It keeps no backup of
the previous boot image.

To check a download, put the ZIP, its `.sha256` and `.sig` files and
`rmx3997/ci/release-signers` from this repository in one directory, then run
(with the ZIP's real name):

```sh
sha256sum -c RMX3997-kernel-VERSION-vN.zip.sha256
ssh-keygen -Y verify -f release-signers -I rmx3997-release -n rmx3997-release -s RMX3997-kernel-VERSION-vN.zip.sig < RMX3997-kernel-VERSION-vN.zip
```

The second command prints `Good "rmx3997-release" signature` for a ZIP signed
by the release key. Releases up to `rmx3997-v23` have no signature file.

## Verification

Every CI build checks the effective config, the CFI/LTO/MODVERSIONS and root
contract, and every imported symbol CRC of all 489 stock OEM modules against the
built `Module.symvers`; see CI builds below. Static ABI equivalence is not a
performance or power claim.

## Known limits

- BBRv3 changes TCP structure layouts that kernel symbol versioning does not
  advertise. OEM accesses were classified statically (all flagged reads
  reviewed, none unsafe), but the change is not certified for every binary
- `TCP_CC_INFO` now reports the larger BBRv3 structure
- CFS bandwidth control and cgroup PIDs remain off
- No performance or battery certification is claimed for the scheduling,
  filesystem, cache or logging defaults

## CI builds

`.forgejo/workflows/build-rmx3997.yml` builds the kernel on the maintainer's
own host runner (`rmx3997-builder`). It runs only on manual dispatch or when an
`rmx3997-*` tag is pushed. Both need write access to this repository, and
there is no pull-request trigger, so outside code never runs on the runner.
Forks and mirrors skip the job. A tag that already has a release (one the
weekly upstream job built and published itself) is not built again.

One run does the following, and any failed gate fails the run:

1. Checks out the exact commit, optionally pinned with the `expected_sha` input.
2. Verifies the host-local inputs against `rmx3997/ci/host-inputs.json`: the
   kernel.org LLVM 18.1.8 clang and LLD, the host Clang and pahole, the whole host Clang r450784e,
   NDK r23 sysroot and kernel-build-tools trees, the stock OEM module corpus
   (489 files), the stock BTF, the boot image layout template and `avbtool`.
   None of these are in the repository. `bpftool` and `lz4` must be installed.
   It also checks that the
   release signing key matches `rmx3997/ci/release-signers` and signs, and
   that the build sandbox starts and cannot reach that key.
3. Freshness gate (`python3 -I rmx3997/ci/upstream.py fresh`): compares every pin
   in `rmx3997/ci/upstreams.json` with the live head of its upstream and prints
   one line per component. A pin that is behind, or a lookup that fails, fails
   the run here, before any compile. Then fetches stock AnyKernel3 at its pin
   (`rmx_ci.py anykernel`).
4. Runs `olddefconfig` and requires the result to equal
   `rmx3997/config/production.config` byte for byte.
5. Builds `Image` and modules with Full LTO inside a systemd scope
   (MemoryMax 16G) under `rmx3997/development/resource-guard.py`, which aborts
   the build before host memory or swap runs out.
6. Acceptance: root, SUSFS, CFI, LTO and MODVERSIONS contract, the Image's
   embedded config, the BakaSU dynamic manager code and the fork manager
   signature in the Image, required root/SUSFS/NTSync symbols,
   and every imported symbol CRC of all stock OEM modules against the built
   `Module.symvers`, then the struct layout gate: every named struct and union
   in the stock kernel's BTF is compared member by member with the built
   kernel, and a difference passes only if it equals the layout recorded from
   the phone-proven kernel in `rmx3997/ci/layout-approved.json`. It also fails
   if any member shares bytes with the `task_struct` reserve slots 4 to 8 that
   the OEM security guard writes. CRCs cannot see these changes; this gate
   rejects the 5.15.223 build that had SysV IPC in slot 4.
7. Packages the ZIP from the pinned AnyKernel3 tree, unmodified, plus the
   `Image` and `rmx3997-provenance.json`, builds a `boot_b` image that stays on
   the host, and fails if the member set breaks the package contract or the
   kernel or any ZIP member contains a host build path.
8. Signs the ZIP with the release signing key (a host-local input, checked by
   step 2 against `rmx3997/ci/release-signers`) and uploads only the ZIP, its
   checksum and its signature as a run artifact. A tag build also publishes a
   release with those three files, then copies that release to the GitHub
   mirror: it waits for the mirrored tag to reach GitHub at the same commit,
   uploads the same three files and checks them byte for byte against the
   Forgejo release. It never creates or moves a tag on GitHub.

The kernel release string names the built commit (`-g<sha12>`), or the tag when
the build checkout has it, as in the weekly job and a `release_tag` run
(`5.15.227-android13-8-rmx3997-v30`).

If a tag's Forgejo release is published but its GitHub copy failed, a manual
dispatch with `github_release_tag` set to that `rmx3997-vN` tag runs only the
copy (`rmx_ci.py github-release`), without building. It uploads only missing
files to an existing GitHub release, changes nothing when the copy is already
complete, and fails on a GitHub draft or any file that differs.

If a `rmx3997-vN` tag exists but has no release (its tag run failed, for
example because an upstream moved before the run started, or the weekly job
pushed the tag and then failed to release it), a manual dispatch on `main`
with `release_tag` set to that tag recovers it: the run checks out the tag's
commit, runs every gate except the freshness gate (a tag is a fixed commit;
an upstream that moved since is taken by the next weekly run), and
publishes the release and its GitHub copy like a tag run. It fails if the
tag already has a release or a draft, if the name is not an `rmx3997-vN`
tag, or if `github_release_tag` is also set. Tags are never pushed again:
GitHub keeps `rmx3997-v*` tags as they are.

Each run (and the weekly upstream run) first removes the build trees of
earlier runs that failed more than 7 days ago (`rmx_ci.py prune-stages`);
their logs, records and ZIPs stay. It then runs the offline tests of the CI
scripts (`python3 -I rmx3997/ci/test_ci.py`); a failing test fails the run
before any upstream, host input or build step.

To run the same checks locally from the top of a checkout (no host inputs
or build needed):

```sh
python3 -I rmx3997/ci/test_ci.py
python3 -I rmx3997/development/test-kmi-whitelist.py --output "$(mktemp -d)/kmi"
python3 -I rmx3997/development/test-resource-guard.py --output "$(mktemp -d)/guard"
python3 -I rmx3997/development/test-provider.py --output "$(mktemp -d)/provider"
python3 -I rmx3997/development/test-provider-kcompress.py --output "$(mktemp -d)/kcompress"
```

Each development test writes its records into the new `--output` directory,
which must not exist yet. `test-provider.py` compiles in `$TMPDIR` and needs it
set to a disk-backed directory (it stops on an unset `TMPDIR` and on a tmpfs such
as a RAM-backed `/tmp`), for example `export TMPDIR="$PWD/../rmx3997-tmp"` after
creating that directory. `python3 -I rmx3997/ci/rmx_ci.py preflight` checks
the host-local inputs and passes only on the build host.

### Upstream updates

`rmx3997/ci/upstreams.json` lists every upstream the kernel takes code from
and the exact commit it is at: AOSP `android13-5.15-lts`, the AOSP
`android13-5.15` security branch, BakaSU, SUSFS, NoMount, Baseband Guard, the
BBRv3 donor (WildKernels/kernel_patches), DroidSpaces, AnyKernel3 and the kernel.org LLVM
toolchain (its newest 18.x release). `python3 -I rmx3997/ci/upstream.py verify`
checks that the vendored files equal those pins.

`.forgejo/workflows/upstream-rmx3997.yml` runs every Monday (and on manual
dispatch). When an upstream has moved, it prepares a candidate on top of main
with the updates applied (the candidate stays inside the run; no branch is
pushed):

- AOSP LTS: merged as a tree snapshot, like the earlier LTS merges.
- AOSP security branch: new commits that are not in LTS are cherry-picked.
- BakaSU, NoMount (the maintainer's own forks): the upstream diff since the
  pin is applied with a 3-way merge onto the local files.
- SUSFS, Baseband Guard (third-party upstreams): never applied automatically.
  Their diff since the pin is reviewed before it is built (build-executed
  files such as Makefile, Kbuild and Kconfig, absolute-path includes,
  `.incbin`), then ported by hand with a pin update.
  `python3 -I rmx3997/ci/upstream.py verify` still checks their vendored files.
- BBRv3, DroidSpaces: never applied automatically. The weekly run says
  whether the move changed a donor file listed as `carried` in
  `upstreams.json`: when none changed, the move needs only a reviewed pin
  update; otherwise a manual port and a pin update.
- kernel.org LLVM: never applied automatically; the entry follows the newest
  x86_64 release of the pinned major series (18) in kernel.org's checksum list,
  and a new release needs a manual port and a pin
  update.
- AnyKernel3: never applied automatically; a new upstream commit needs a
  reviewed pin update, and the build then ships that stock tree. A release of
  the weekly job names such a pin change in its notes and History row.

A component that moved upstream and could not be applied (a merge conflict, a
file that needs a manual port, one of the manual components above, or a branch
that moved during the run) fails the run at that point with a line naming the
component and the reason. Nothing is built, tagged or released from a
partially refreshed tree, even when other components applied cleanly. The
upstreams are checked when the run starts and again as each component is
applied, not after the build begins: a component that moves during the build
is released by the next weekly run. When every component is current the run
does nothing. A NoMount update also stops
before the build when the fork's `.forgejo/update.json` names a metamodule
release built from other NoMount kernel source than the new pin: that kernel
source has no metamodule release yet.

`python3 -I rmx3997/ci/upstream.py preview` shows before a port what each
moved subtree or report component would touch: the commits since the pin, the
changed vendored files with the `local_modified` and `manual_paths` ones named
(those need a hand port), whether a donor file listed as `carried` in
`upstreams.json` (BBRv3, DroidSpaces) changed, the BakaSU tag at the tip and
whether a NoMount
metamodule release exists for the tip. It only fetches into the upstream
caches; it changes neither the checkout nor any pin. An AOSP merge conflict
shows only in the candidate step.

`olddefconfig` may add new symbols; a change to any existing option fails the
run. The run then picks the next `rmx3997-vN` tag and adds one commit with the
README History row, the updated pins named in this README and the "Changes in
this release" section of the release notes, which also lists the subjects of
commits landed on main by hand since the previous release tag. That exact commit goes through the
same config, build and acceptance gates as a tag build, including the struct
layout gate, and is packaged under the tag's name.

Only when every gate passes, the run fast-forwards main to that commit and
pushes the annotated tag in one atomic push (it fails if main moved during the
run), then publishes the release and its GitHub copy from the ZIP it built,
exactly as a tag build does. That run is the release build; the tag push does
not start a second one. If any gate fails, nothing is pushed. The result, with the
upstream commit lists, any component that blocked the run and a link to the
upstream diff since the pin of each moved component the run did not apply, is
posted to the `Upstream updates` issue. A run whose upstream lookup itself fails (the check
step) posts nothing: it ends red before any candidate is prepared.

## License

The kernel source is Linux, licensed under GPL-2.0; [COPYING](COPYING) is the
short pointer this tree ships and the full text is in
[LICENSES/preferred/GPL-2.0](LICENSES/preferred/GPL-2.0). The release ZIP carries
AnyKernel3 unmodified, under its own license (`LICENSE` in the ZIP). Its tool
binaries under `tools/` (busybox, magiskboot and the others) come as AnyKernel3
ships them, without license files of their own.

The project's own build, packaging and acceptance scripts are provided under
GPL-2.0 as well, to match the kernel they operate on.

Nothing here is affiliated with or endorsed by realme, Oplus or MediaTek. No
vendor firmware, proprietary module or signing material is redistributed.

## Repository layout

`rmx3997/config/` build configuration (`production.config`) and KMI symbol list.
`rmx3997/ci/` build, gate, release and upstream scripts with their pins;
`.forgejo/workflows/` runs them.
`rmx3997/build-argv.json`, `build-environment.json` make arguments and
environment of delivery E with today's compiler path; the current build is
`rmx3997/ci/build.sh`.
`rmx3997/delivery-provenance.json` machine-readable record of the development
deliveries up to E (2026-11-06); the `rmx3997-vN` releases are in the History
table.
`rmx3997/development/` the current resource guard, packager and regression
tests, and historical tooling (see its README).
`rmx3997/installer/`, `rmx3997/provider/`, `approved-baseline.json` and the
config fragments are earlier interfaces kept for provenance; they are not
current entry points. Their shell scripts carry shellcheck directives (the
Android shells provide `local`; two variables are read by sourced files), and
the source hashes in `approved-baseline.json` and the retired provider
packager are re-recorded for those comment lines.

## History

| Release | Kernel | Change |
| --- | --- | --- |
| `rmx3997-v1` | 5.15.197 | First CI release |
| `rmx3997-v2` | 5.15.223 | Merge of AOSP `android13-5.15-lts` |
| `rmx3997-v3` | 5.15.223 | `android13-5.15` security fixes (November 2026), nftables |
| `rmx3997-v4` | 5.15.223 | BBRv3 per-socket context ownership, user namespace creation requires CAP_SYS_ADMIN |
| `rmx3997-v5` | 5.15.223 | `/dev/ntsync` usable by apps |
| `rmx3997-v6` | 5.15.223 | NFSv4 client |
| `rmx3997-v7` | 5.15.223 | AmneziaWG |
| `rmx3997-v8` | 5.15.223 | SUSFS v2.4.0 |
| `rmx3997-v9` | 5.15.223 | `android13-5.15` security branch update (wrapfd driver, not enabled) |
| `rmx3997-v10` | 5.15.223 | `android13-5.15-lts` update (exec timer, memcg and tracing fixes), BakaSU 35259 |
| `rmx3997-v11` | 5.15.223 | NoMount `6298d58a` engine update (metamodule 713), adbd and jdwp-control sockets hidden from apps, `select_idle_capacity` scan order, 500 ms default timeout for userspace wakelocks, fanotify, cgroup v1 `devices` controller and `br_netfilter` (all three with unchanged stock struct layouts) |
| `rmx3997-v12` | 5.15.225 | Upstream update: Linux 5.15.225 (from 5.15.223), BakaSU `7b65bde0`, config refresh |
| `rmx3997-v13` | 5.15.226 | Upstream update: Linux 5.15.226 (from 5.15.225), `android13-5.15` security branch update (wrapfd driver, not enabled), BakaSU `cac1e793`, NoMount `c803cbf0` (metamodule 790), Baseband Guard `48d9fdea`, stock struct layouts kept, config refresh |
| `rmx3997-v14` | 5.15.226 | BakaSU from the owner's fork at `8fa29976`, nothing else changed |
| `rmx3997-v15` | 5.15.226 | Installer is now stock AnyKernel3 as in the GKI kernels; BBRv3 from WildKernels/kernel_patches as in the GKI kernels; WildKernels unicode decomposition fix; BIC congestion control built in; DroidSpaces tracked; the GKI kernels' BakaSU/SUSFS corrections |
| `rmx3997-v16` | 5.15.226 | MGLRU on by default, as the GKI kernels |
| `rmx3997-v17` | 5.15.226 | Upstream update: `android13-5.15` security branch update (HID wacom fix), SUSFS v2.4.0 at `3bd8b451` (sus paths hidden from isolated processes), NoMount `87b05967` (metamodule 796) |
| `rmx3997-v18` | 5.15.227 | Upstream update: Linux 5.15.227 (from 5.15.226), `android13-5.15` security fixes now carried by the LTS (fuse-bpf, vmscan), BakaSU `6cf01894`, SUSFS v2.4.0 at `2010e4ba` (exact SELinux type matching), NoMount `588906ee` (metamodule 810), stock struct layouts kept, config refresh |
| `rmx3997-v19` | 5.15.227 | Upstream update: BakaSU `182472c8`, SUSFS v2.4.0 at `b6cd638a` (KernelSU and SUSFS symbols removed from the kernel symbol table at build time instead of filtered from `/proc/kallsyms`), DroidSpaces reviewed at `7a270f00` |
| `rmx3997-v20` | 5.15.227 | Upstream update: NoMount `8b4e21aa` from the owner fork (metamodule 951): readdir cursors tracked per open directory, freeze protection on the backing filesystem for forwarded writes, fallocate, fiemap, file attributes and O_DIRECT forwarded to the backing file; DroidSpaces reviewed at `7bf4efab` |
| `rmx3997-v21` | 5.15.227 | BakaSU version name now carries the tag of the pinned commit, `v4.2.0-rc3-ci17` (was `v4.2.0-rc3-ci16`); nothing else changed |
| `rmx3997-v22` | 5.15.227 | Upstream update: BakaSU `469d1107` (`v4.2.0-rc3-ci24`, SELinux policy patching fixes), NoMount `e18fd0be` from the owner fork (metamodule 983): the backing inode's generation reported without opening the backing file, a listing no longer ends early after a page whose entries were all hidden; DroidSpaces reviewed at `0fbda401` |
| `rmx3997-v23` | 5.15.227 | Upstream update: `android13-5.15-lts` `cb2c7097` (arm64 ptrace `orig_x0` fix, Bluetooth and qla2xxx fixes), 21 `android13-5.15` security fixes (MGLRU page-table walk, DAMON, RCU, cfg80211), BakaSU `df9edc51` (`v4.2.0-rc3-ci25`), SUSFS v2.4.0 at `5ce1171a` (reviewed; symbol-hiding list update), NoMount `e54edc86` from the owner fork (metamodule 992): negative lookups no longer cached, no ESTALE on a whited-out name at the end of a weak revalidation |
| `rmx3997-v24` | 5.15.227 | Upstream update: 29 `android13-5.15` security fixes (TCP ehash/lhash2 transitions, `IPV6_ADDRFORM` removed, MGLRU and workingset shadow-node fixes, DMA heap recycle ioctl, wrapfd), BakaSU `756ffdd5` (`v4.2.0-rc3-ci28`), SUSFS v2.4.0 at `c3ab23fd` (reviewed; SUSFS fsnotify names, symbol-hiding list update), NoMount `7a18fec3` from the owner fork (metamodule 1047): cached backing inode, lighter lookups and file operations, chattr of the backing file followed, random name-hash salt; DroidSpaces pin reviewed; build runs in a bubblewrap sandbox and the ZIP is signed |
| `rmx3997-v25` | 5.15.227 | Upstream update: 1 `android13-5.15` security fix (xfrm bundle creation holds the network device under RCU), BakaSU `f0b56663` (`v4.2.0-rc3-ci29`), NoMount `7d4524bf` from the owner fork (metamodule 1098): multipage requests up to 1 MiB, alias collisions accepted on module load, faster walk and revalidation; BBRv3 donor and DroidSpaces pins reviewed |
| `rmx3997-v26` | 5.15.227 | BakaSU symbol hiding: the kernel symbol table no longer carries the BakaSU names the hiding list lacked (the `__initstub__` form of the kernelsu init stub, the `setup_ksu_cred_*` helpers, the supercall handlers, the `selinux_hide` statics); NoMount `9da2115e` from the owner fork (metamodule 1098, kernel source unchanged) |
| `rmx3997-v27` | 5.15.227 | Compiler: kernel.org LLVM 18.1.8 (was ZyC Clang 18.0.0git). Upstream update: 2 `android13-5.15` security fixes (FUSE-BPF backing file lookup gated on the connection, kbuild ordering), BakaSU `df0e5a2f` (`v4.2.0-rc3-ci32`; UID policy notifications, fastbootd rescue, KernelSU toolkit support removed upstream) with its new names hidden from the symbol table, SUSFS v2.4.0 at `50603784` (reviewed, nothing to take), NoMount `f5c59c3f` from the owner fork (metamodule 1116, kernel source unchanged); BBRv3 donor and DroidSpaces pins reviewed |
| `rmx3997-v30` | 5.15.227 | Upstream update: BakaSU `c14e0e17` |
| `rmx3997-v31` | 5.15.227 | Upstream update: 11 `android13-5.15` fixes (USB accessory gadget: use after free, races and unbounded HID allocations; USB gadget control endpoint reset; DMA-BUF heap page pool), BakaSU `5afa8127` (`v1.0.0-ci34`) with its new names hidden from the symbol table, NoMount `c79b4b0f` from the owner fork (protocol 24, metamodule 1335), SUSFS v2.4.0 at `9817513a`; BBRv3 donor and DroidSpaces pins reviewed |
| `rmx3997-v32` | 5.15.227 | USB: serial drivers built in (FTDI, CP210x, CH341), a CD-ROM image over 2.2 GB is shown to the PC as a DVD instead of being cut at 2.36 GB, `forced_eject`; ISO9660, Joliet and UDF images can be mounted on the phone |

`rmx3997-v27` is a tag without a release: its build failed, and its changes
first shipped in `rmx3997-v30`. The numbers 28 and 29 were withdrawn and are
not used again.

Earlier development deliveries (baseline, networking, parity, D1, D2, E) are
recorded in `rmx3997/delivery-provenance.json`.
