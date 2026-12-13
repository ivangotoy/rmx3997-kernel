#!/bin/bash
# Run one command (the kernel make) in a bubblewrap sandbox.
#
# usage: sandbox.sh [--ro PATH]... [--rw PATH]... -- COMMAND [ARG]...
#
# Inside, only /usr, /etc and the named paths exist, each at its own absolute
# path (so the build sees the paths it sees outside): --ro paths read-only,
# --rw paths writable. A --ro git work tree also gets its object alternates
# read-only. The home directory, its credentials and keys, the docker and
# D-Bus sockets under /run, the network and the host's processes are not
# reachable. The environment is cleared except for the build variables
# below; HOME names a directory that does not exist. Exit code 71: the
# sandbox could not be set up.
set -Eeuo pipefail

die() { echo "FAIL: sandbox: $*" >&2; exit 71; }
command -v bwrap > /dev/null || die 'bwrap (bubblewrap) is not installed'

rows=()
add() {
  [ -e "$2" ] || die "$1 path does not exist"
  local p
  p=$(realpath -- "$2")
  rows+=("${#p}"$'\t'"$1"$'\t'"$p")
}
while [ $# -gt 0 ]; do
  case $1 in
    --ro|--rw)
      [ $# -ge 2 ] || die "$1 needs a path"
      add "$1" "$2"
      if [ "$1" = --ro ] && [ -f "$2/.git/objects/info/alternates" ]; then
        while IFS= read -r alt; do
          [ -n "$alt" ] && add --ro "$alt"
        done < "$2/.git/objects/info/alternates"
      fi
      shift 2;;
    --) shift; break;;
    *) die "unexpected argument: $1";;
  esac
done
[ $# -gt 0 ] || die 'no command'

args=(--unshare-all --die-with-parent --new-session --clearenv
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/bin /sbin
  --symlink usr/lib /lib --symlink usr/lib /lib64 --ro-bind /etc /etc
  --dev /dev --proc /proc --tmpfs /tmp)
# Shorter paths first, so a path nested in another is bound over it.
if [ ${#rows[@]} -gt 0 ]; then
  while IFS=$'\t' read -r _ mode path; do
    if [ "$mode" = --ro ]; then args+=(--ro-bind "$path" "$path"); else args+=(--bind "$path" "$path"); fi
  done < <(printf '%s\n' "${rows[@]}" | sort -n -s -k1,1)
fi

for v in PATH LC_ALL TZ TMPDIR PYTHONPYCACHEPREFIX BRANCH KMI_GENERATION \
    KBUILD_BUILD_HOST KBUILD_BUILD_USER KBUILD_BUILD_VERSION KBUILD_BUILD_TIMESTAMP \
    SOURCE_DATE_EPOCH KCFLAGS HOSTCFLAGS HOSTLDFLAGS USERCFLAGS USERLDFLAGS; do
  if [ -n "${!v+x}" ]; then args+=(--setenv "$v" "${!v}"); fi
done
args+=(--setenv HOME /nonexistent-home --chdir "$PWD")

exec bwrap "${args[@]}" -- "$@"
