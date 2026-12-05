RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has two files: the AnyKernel3 ZIP and its SHA-256 checksum.

## Changes in this release

- `bakasu` (`main`): `6cf01894`..`182472c8`, KSU_VERSION 35523. No kernel change: the range adds manager and CI tests only.
- `susfs` (`gki-android13-5.15`): `2010e4ba`..`b6cd638a`, still SUSFS v2.4.0. With `CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS`, KernelSU and SUSFS symbols are now left out of the kernel symbol table when the kernel is built, instead of being filtered from each `/proc/kallsyms` read, so they are also gone from in-kernel symbol lookups. Upstream's name list is matched against whole symbol names (and their `.cfi_jt`/`.llvm.` variants) rather than as prefixes, so no stock kernel symbol is dropped, and the name prefixes hidden before are still hidden, which covers the BakaSU names the list lacks. The KernelSU patch update only rewords the option's help text.
- `droidspaces` reviewed at `7a270f00`, nothing to take: the carried SysV IPC patch is unchanged, and the kernel options its new CPU pinning and IPv6 port forwarding use were already enabled.
- Nothing else changed in the kernel since `rmx3997-v18`.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | ZyC Clang 18, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 810) |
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
