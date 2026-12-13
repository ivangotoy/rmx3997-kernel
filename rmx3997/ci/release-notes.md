RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- `aosp-lts` (`android13-5.15-lts`): `f8168587`..`cb2c7097`, still Linux 5.15.227. arm64 ptrace keeps `orig_x0` in step with a tracer's change of the first syscall argument, so seccomp, audit and syscall restart see the argument the syscall runs with; the signal code gains a per-task flag that keeps `TIF_NOTIFY_SIGNAL` from interrupting a section; a Bluetooth connection device holds a reference on its HCI device and moves only rfcomm tty children before it goes; qla2xxx target command fixes (driver not built).
- `aosp-security` (`android13-5.15`): `bd343994`..`d868139a`, 21 fixes not yet in the LTS branch: MGLRU no longer walks page tables through stale stack copies of PUD/PMD entries, DAMON region and quota fixes, an RCU lazy-shrinker budget underflow fix, cfg80211 connect-result length capping and SSID tracking, wrapfd mappings can no longer be executable (wrapfd is not enabled in this kernel), and selftest build fixes.
- `bakasu` (`main`): `469d1107`..`df9edc51`, KSU_VERSION 35583, version name `v4.2.0-rc3-ci25`. The range changes only the fork's CI; the kernel source is unchanged.
- `susfs` (`gki-android13-5.15`): `b6cd638a`..`5ce1171a`, still SUSFS v2.4.0, reviewed before the port. The symbol-hiding list takes the new upstream names; the SUSFS sources are unchanged.
- `nomount` (`main`): `e18fd0be`..`e54edc86` from the owner's fork `ivangotoy/nomount`, still NoMount protocol 23; install the matching metamodule release `v2.3.1-992-17d1c11-dev-ci13` (versionCode 992), built from the same kernel source. A negative lookup result (a whited-out or missing name) is no longer cached as a negative dentry, a path walk that ends on a whited-out name through weak revalidation no longer fails with ESTALE, and a dead rebinding helper is gone. The local corrections are kept.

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
