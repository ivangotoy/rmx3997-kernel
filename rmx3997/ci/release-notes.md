RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has two files: the AnyKernel3 ZIP and its SHA-256 checksum.

## Changes in this release

- Linux 5.15.227 (from 5.15.226): `aosp-lts` (`android13-5.15-lts`) `52f96c99`..`f8168587`. Two of its fixes add a member to a struct of the stock kernel (software node owner, hci_qca debugfs directory); both are kept with the stock struct layout, the new data lives behind the struct in the same allocation. The SUSFS kstat hook in `vfs_statx()` now runs after the upstream `vfs_getattr()` error check.
- `aosp-security` (`android13-5.15`): `44c653d7`..`bd343994`. Its three commits (fuse-bpf lookup reference fixes, vmscan priority reset and incremental cgroup iteration) are in this kernel through the 5.15.227 LTS merge.
- `bakasu` (`main`): `8fa29976`..`6cf01894`, KSU_VERSION 35520. Kernel changes: `strncpy()` replaced by `strscpy()`/`strscpy_pad()`, GET_MANAGERS reports how many managers it copied, a last-manager app id that a rescan no longer finds is dropped, the module blacklist field is renamed. The rest is manager, ksud and CI work.
- `susfs` (`gki-android13-5.15`): `3bd8b451`..`2010e4ba`, still SUSFS v2.4.0. SUSFS SELinux types are now matched by their exact type value instead of by hash bucket, and the hidden access-vector rules use a cheaper hash. The KernelSU patch update only follows upstream KernelSU code and changes nothing in BakaSU.
- `nomount` (`dev`): `87b05967`..`588906ee`, 12 kernel commits, NoMount protocol 23 (metamodule versionCode 810). Read-only opens of regular files on ext4, F2FS, EROFS, squashfs, tmpfs and ramfs are served from the backing file's page cache without opening the backing file; fsync, splice and llseek follow the same path; encrypted backings are read directly once their key is set; the directory and file nodes are unified. Memory mappings still go through the backing file, which is now opened for a mapping on that path with the flags of the read-only open, so files over 2 GiB map too.
- `droidspaces` reviewed at `624c9c55`, nothing to take.
- Nothing else changed in the kernel since `rmx3997-v17`.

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
