RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has two files: the AnyKernel3 ZIP and its SHA-256 checksum.

## Changes in this release

- `nomount` (`main`): `588906ee`..`8b4e21aa`, now taken from the owner's fork `ivangotoy/nomount` (which merges upstream maxsteeel `dev`), still NoMount protocol 23; install the matching metamodule release `v2.3.1-951-5f19ecb-dev-ci10` (versionCode 951), built from the same kernel source. Directory listings track their readdir cursors per open directory instead of by a fixed position signature, so a real filesystem position can no longer be taken for a NoMount cursor. Writes, splice writes and fallocate forwarded to the backing file hold the backing filesystem's freeze protection; fallocate, fiemap, `lsattr` file attributes, fsync and O_DIRECT reads reach the backing file; setattr and xattr changes honour a read-only backing mount; file and directory rules backed on their own target filesystem are refused. The local corrections are kept: LSM and permission checks on the backing file (now also for the newly forwarded O_DIRECT read and fallocate), mmap through the backing file, `FILEID_INVALID` from `encode_fh`, the payload copy, the reboot-notifier shutdown and the built-in lifetime without an exit path.
- `droidspaces` reviewed at `7bf4efab`, nothing to take: the carried SysV IPC patch is unchanged, and the IPv6 MASQUERADE its port forwarding now adds uses kernel options that were already enabled.
- Nothing else changed in the kernel since `rmx3997-v19`.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | ZyC Clang 18, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 951) |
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
