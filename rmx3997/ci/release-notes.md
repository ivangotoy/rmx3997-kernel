RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has two files: the AnyKernel3 ZIP and its SHA-256 checksum.

## Changes in this release

- `bakasu` (`main`): `182472c8`..`469d1107`, KSU_VERSION 35580, version name `v4.2.0-rc3-ci24`. SELinux policy patching: the policy length now counts new types, type attributes, permissive types and filename transitions, removing an xperm rule clears its bits, cross-driver xperm ranges are split into per-function rules, the whole filename transition chain is walked before a source type moves, and typeattribute errors name the right type. The throne tracker frees its request when it cannot be queued, and deleting an umount-list path checks its length like an add.
- `nomount` (`main`): `8b4e21aa`..`e18fd0be` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; install the matching metamodule release `v2.3.1-983-df0ce8e-dev-ci12` (versionCode 983), built from the same kernel source. Common ioctls on a redirected file (file flags, inode generation, size queries) are answered without opening the backing file, and a redirected file reports the backing inode's generation. A directory listing goes on reading when a page of real entries was all hidden by rules (FUSE reads one page per call), instead of ending the real entries early; an opaque directory's native view lists its native-file children. The local corrections are kept, including the LSM check on the backing file for every ioctl that is still forwarded to it.
- `droidspaces` reviewed at `0fbda401`, nothing to take: the carried SysV IPC patch is unchanged, and the range changes only the userspace tool, scripts and device lists.
- Nothing else changed in the kernel since `rmx3997-v21`.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | ZyC Clang 18, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 983) |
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
