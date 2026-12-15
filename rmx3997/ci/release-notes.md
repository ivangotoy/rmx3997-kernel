RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- `aosp-security` (`android13-5.15`): `aead46e2`..`83337058`, 1 fix not yet in the LTS branch, still Linux 5.15.227. IPsec bundle creation reads the route's network device under RCU, so a device that goes away during `xfrm_bundle_create` or the dummy bundle path is no longer used after it is freed. Exported symbol CRCs and the stock struct layouts are unchanged.
- `bakasu` (`main`): `756ffdd5`..`f0b56663`, KSU_VERSION 35606, version name `v4.2.0-rc3-ci29`. The range changes ksud (dependency update; saved props kept with mode 0600), the manager (the fork release key counts as an official signature), the fork's documentation and CI; the kernel source is unchanged.
- `nomount` (`main`): `7a18fec3`..`7d4524bf` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; install the matching metamodule release `v2.3.1-1098-4216f10-dev-ci19` (versionCode 1098), built from the same kernel source. A request can now carry a batch of up to 1 MiB instead of one 4 KiB page (the kernel still takes it as one private copy before it parses it), module load accepts alias collisions, already-hooked dentries are skipped, dentry invalidation is skipped under purely virtual parents, the virtual topology boundary is resolved top-down, and revalidation and rule cache lookups reuse the cached backing inode and rule data. The local corrections are kept.
- `bbrv3` and `droidspaces`: pins moved to `c25b0bc5` and `7a4822dc` after review; the carried patches are unchanged.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | ZyC Clang 18, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 1098) |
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
