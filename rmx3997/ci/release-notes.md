RMX3997 kernel **{kernel}** for the realme 12x 5G (RMX3997, EU), built by Forgejo Actions from commit `{commit}`.

The release has three files: the AnyKernel3 ZIP, its SHA-256 checksum and its SSH signature (`.sig`, verified with `rmx3997/ci/release-signers` as the README shows). ZIP SHA-256: `{zip_sha256}`

## Changes in this release

- The phone as CD/DVD drive: a CD-ROM image over 2.2 GB is shown to the PC as a DVD. Before, it was cut at 2.36 GB, so large Windows and Linux ISOs were broken. PiKVM DVD emulation by Maxim Devaev, from the port in ravindu644/USB-Arsenal; `struct fsg_lun` keeps the stock layout.
- `forced_eject` for the mass storage gadget (Linux 6.0, backport by nikakvo): an image can be taken out while the PC locks the drive.
- USB serial built in: FTDI, CP210x and CH341 adapters appear as `/dev/ttyUSB*`. CDC-ACM (`/dev/ttyACM*`) was already there.
- ISO9660, Joliet and UDF built in: root can mount ISO images on the phone. Mount images you do not trust read-only.

## Kernel features

| Area | What is included |
| --- | --- |
| Base | Linux {version}, Android13-5.15 GKI, KMI 8: AOSP `android13-5.15-lts` plus the `android13-5.15` security fixes that have not reached the LTS branch yet |
| Compiler | kernel.org LLVM 18.1.8, Full LTO |
| Root | BakaSU (KernelSU fork, from the `ivangotoy/BakaSU` fork), SUSFS |
| Module mounting | NoMount, protocol 24 (metamodule versionCode 1335) |
| Security | Clang CFI for the kernel and OEM modules, strong stack protector, Baseband Guard |
| OEM compatibility | Stock vendor modules load unchanged: OEM security guard, sched_assist, binder strategy, F2FS appboost and compression, ZRAM and HybridSwap |
| TCP congestion control | BBRv3 (`bbr3`, default) with per-socket context ownership, BBR, BIC, CUBIC, Westwood, HTCP |
| Queue disciplines | CAKE, PIE, FQ-PIE |
| Firewall and NAT | nftables (inet, IPv4, IPv6, ARP, bridge, netdev; NAT, conntrack, FIB, TPROXY, `nft_compat` for iptables-nft), IPv6 NAT and MASQUERADE, hop-limit match, ipset, xt `set`, `LOG`, `recent`, `addrtype`, TTL target, CONNMARK |
| VPN and virtual networking | WireGuard and AmneziaWG (both built in), TUN, MACVLAN |
| Containers | User (creation requires CAP_SYS_ADMIN), IPC, PID, UTS, network and cgroup namespaces, SysV IPC, POSIX message queues, OverlayFS, FUSE, cgroup v1 `devices` controller, fanotify, bridge netfilter |
| Windows compatibility | NTSync, `/dev/ntsync` usable by apps |
| Filesystems | F2FS, ext4, EROFS, CIFS/SMB3, NFSv4 client (4.0, 4.1, 4.2), ISO9660, Joliet, UDF, tmpfs with xattrs and POSIX ACLs |
| USB | The phone as USB drive or CD/DVD drive of any image size, serial adapters (FTDI, CP210x, CH341, CDC-ACM) |
| Memory | memfd ashmem compatibility, MGLRU built in and on by default |

## Not enabled

CFS bandwidth control, the cgroup PIDs controller, and automatic devtmpfs mounting.
