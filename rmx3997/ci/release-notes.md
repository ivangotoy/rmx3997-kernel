RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- `aosp-security` (`android13-5.15`): `d868139a`..`aead46e2`, 29 fixes not yet in the LTS branch, still Linux 5.15.227. TCP no longer allows a socket to move between the established and listener hash tables in a wrong order, and a time-wait socket records its unhashed state; the `IPV6_ADDRFORM` socket option, which turned an IPv6 socket into an IPv4 one, is removed, so `setsockopt(IPV6_ADDRFORM)` now fails with `ENOPROTOOPT`; MGLRU keeps the workingset hint on refaults across memory cgroups and paces offlined cgroups like online ones; workingset shadow nodes are compared node-wide, with a new vendor hook in `count_shadow_nodes`; the DMA heap `DMA_HEAP_IOCTL_RECYCLE` ioctl is added with the existing heap interface kept (the system heap is not built in this kernel); wrapfd ownership and mapping fixes (wrapfd is not enabled in this kernel); selftest updates. Exported symbol CRCs and the stock struct layouts are unchanged.
- `bakasu` (`main`): `df9edc51`..`756ffdd5`, KSU_VERSION 35599, version name `v4.2.0-rc3-ci28`. The range changes ksud, the manager and the fork's CI; the kernel source is unchanged.
- `susfs` (`gki-android13-5.15`): `5ce1171a`..`c3ab23fd`, still SUSFS v2.4.0, reviewed before the port. The SD card monitor's fsnotify group and watch get SUSFS-specific names, and the symbol-hiding list takes the new upstream names; the names BakaSU still uses stay hidden.
- `nomount` (`main`): `e54edc86`..`7a18fec3` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; install the matching metamodule release `v2.3.1-1047-6a7d324-dev-ci17` (versionCode 1047), built from the same kernel source. The backing inode is cached for revalidation, open and attribute calls, lookups and file operations take fewer steps, a redirected file follows a later `chattr` of its backing file, a rule keeps a symlink as its backing except for an opaque directory rule reached through a directory symlink, the name hash uses a random salt set at boot, and callers without `CAP_SYS_ADMIN` get `ENODEV`. The local corrections are kept.
- `droidspaces`: pin moved to `508d28a7` after review; the carried SysV IPC KABI patch is unchanged.
- Build and release: `make` runs in a bubblewrap sandbox without the home directory, credentials or the Docker socket; the host Clang, NDK sysroot and build-tools trees are pinned file by file; the ZIP is signed and its SHA-256 is named in this text.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | ZyC Clang 18, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 23 (metamodule versionCode 1047) |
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
