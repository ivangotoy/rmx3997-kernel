This diagnostic consumer is the unmodified `userspace/src/nm.c` and `nm.h`
from maxsteeel/nomount commit bf1847f98fed382369c43bfd652cd93774b9b8e3.
It uses the packed 4096-byte pointer-through-add_key protocol, not Netlink.
Source license text: the pinned repository's GPL version 3 (fs/nomount/LICENSE),
copied unchanged. The kernel's existing MODULE_LICENSE("GPL") is retained.

Historical: the first RMX3997 NoMount increment, which this consumer was
checked against, accepted regular-file rules below existing writable ext4
parents, with regular unencrypted/unverified backing on the same superblock.
Rule flags, directory overlays, virtual parent creation, symlink/special-file
backing and other filesystems returned errors. Synthetic link/unlink/rename also
returned EOPNOTSUPP before the real filesystem callback. No copy-up was supplied. Filesystem ioctl and splice forwarding returned EOPNOTSUPP; generic VFS fd ioctls retained their normal behavior.
Backing changes after rule creation kept the pinned object; path-rebinding and
parent rename semantics were outside this diagnostic contract. The kernel now
vendors NoMount at the pin in `../../ci/upstreams.json`, whose behavior differs.

The CLI intentionally reports command success via payload.status. add_key
returns ECANCELED after processing. Transport, keyring/SELinux, capability and
seccomp denials leave the sentinel status unchanged and must not be treated as
feature success. An Android root shell must have CAP_SYS_ADMIN, add_key allowed
by seccomp, and write access to its thread keyring under the actual LSM domain.
No policy change, daemon, metamodule, startup or installation script is included.

The paired nomount-runtime.inc is a disposable guest fixture, never a startup
program.
