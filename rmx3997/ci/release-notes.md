RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- BakaSU symbol hiding: the kernel symbol table no longer carries the BakaSU names that the hiding list in `scripts/kallsyms.c` lacked, among them the `__initstub__` form of the kernelsu init stub, the `setup_ksu_cred_*` helpers, the supercall dispatch handlers and the `selinux_hide` statics. Every added entry is a whole name, which covers its `.cfi` and `.cfi_jt` variants, and no stock object of this kernel defines any of them.
- `nomount` (`main`): `7d4524bf`..`9da2115e` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; the range changes only the fork's module CI script, so the kernel source is unchanged and the matching metamodule release `v2.3.1-1098-4216f10-dev-ci19` (versionCode 1098) still applies.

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
