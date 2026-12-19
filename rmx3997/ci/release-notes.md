RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- Compiler: kernel.org LLVM 18.1.8 (ClangBuiltLinux clang and LLD, LLVM `3b5b5c1e`) replaces ZyC Clang 18.0.0git, as in the GKI 6.6 kernel. Same make variables, Full LTO and CFI; `olddefconfig` changes only the compiler version symbols.
- `aosp-security` (`android13-5.15`): `83337058`..`93ea9e11`, 2 commits not yet in the LTS branch: FUSE-BPF attaches a backing file on lookup only for connections that allow it (no `default_permissions`, protocol 7.31 or later), so AppFuse-style mounts can no longer pass a backing file descriptor; and a kbuild ordering fix for `scripts` and `scripts_unifdef`.
- `bakasu` (`main`): `f0b56663`..`df0e5a2f` from the owner's fork `ivangotoy/BakaSU` (`v4.2.0-rc3-ci32`), 40 commits, 29 of them upstream BakaSU merged into the fork: UID policy snapshots and change notifications, KernelSU marks separated from `TIF_SYSCALL_TRACEPOINT`, a volume-up fastbootd rescue, sepolicy patching requires the `LOAD_POLICY` permission, non-exported SELinux symbols resolved by name, balanced file references when wrapped files are reopened. Upstream removed KernelSU toolkit support, so `CONFIG_KSU_TOOLKIT_SUPPORT` is gone from the config; with multi-manager support off (as in the GKI kernels) the dynamic manager signature is no longer built in.
- BakaSU symbol hiding: the names the BakaSU update adds (the tracepoint marker helpers, the UID policy helpers, the fastbootd rescue counter check and the resolved SELinux function pointers) are left out of the kernel symbol table like the other BakaSU names.
- `susfs` (`gki-android13-5.15`): `c3ab23fd`..`50603784` reviewed, still v2.4.0; the range changes only the KernelSU-side patch (upstream KernelSU marker API, a 6.6-only seccomp fix), nothing that applies to this kernel.
- `nomount` (`main`): `9da2115e`..`f5c59c3f` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; the kernel source is unchanged, and the matching metamodule release is `v2.3.1-1116-4b84950-dev-ci20` (versionCode 1116).
- BBRv3 donor (WildKernels/kernel_patches `14baf6a7`) and DroidSpaces (`0595f961`) pins reviewed: no carried file changed.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | kernel.org LLVM 18.1.8, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 1116) |
| Security | Clang CFI for the kernel and OEM modules, strong stack protector, Baseband Guard |
| OEM compatibility | Stock vendor modules load unchanged: OEM security guard, sched_assist, binder strategy, F2FS appboost and compression, ZRAM and HybridSwap |
| TCP congestion control | BBRv3 (`bbr3`, default) with per-socket context ownership, BBR, BIC, CUBIC, Westwood, HTCP |
| Queue disciplines | CAKE, PIE, FQ-PIE |
| Firewall and NAT | nftables (inet, IPv4, IPv6, ARP, bridge, netdev; NAT, conntrack, FIB, TPROXY, `nft_compat` for iptables-nft), IPv6 NAT and MASQUERADE, hop-limit match, ipset, xt `set`, `LOG`, `recent`, `addrtype`, TTL target, CONNMARK |
| VPN and virtual networking | WireGuard and AmneziaWG (both built in), TUN, MACVLAN |
| Containers | User (creation requires CAP_SYS_ADMIN), IPC, PID, UTS, network and cgroup namespaces, SysV IPC, POSIX message queues, OverlayFS, FUSE, cgroup v1 `devices` controller, fanotify, bridge netfilter |
| Windows compatibility | NTSync, `/dev/ntsync` usable by apps |
| Filesystems | F2FS, ext4, EROFS, CIFS/SMB3, NFSv4 client (4.0, 4.1, 4.2), tmpfs with xattrs and POSIX ACLs |
| Memory | memfd ashmem compatibility, MGLRU built in and on by default |

## Not enabled

CFS bandwidth control, the cgroup PIDs controller, and automatic devtmpfs mounting.
