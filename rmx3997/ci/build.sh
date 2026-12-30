#!/bin/bash
# Build the RMX3997 kernel from a clean checkout into "$1/out".
#
# Make variables and environment of delivery E, plus the KCFLAGS path strip
# below; the compiler is kernel.org LLVM 18.1.8. The host-local toolchain
# paths are fixed below; they must be the paths pinned in host-inputs.json,
# which rmx_ci.py preflight verifies.
# The build runs in a systemd user scope (MemoryHigh=12G, MemoryMax=16G)
# under rmx3997/development/resource-guard.py, which aborts the whole build
# before host memory or swap is exhausted; make itself runs in the
# rmx3997/ci/sandbox.sh bubblewrap sandbox.
set -Eeuo pipefail

STAGE=${1:?usage: build.sh STAGE}
JOBS=${RMX_JOBS:-16}
SRC=$(git rev-parse --show-toplevel)
cd "$SRC"

# --- bbr3 source checks
# As the GKI builds: the BBRv3 loss hook is dispatched by a congestion-control
# flag, never by comparing the CC name.
grep -Fq '#define TCP_CONG_HAS_LOSS_HOOK' include/net/tcp.h || { echo "FAIL: BBRv3 loss-hook flag is absent"; exit 1; }
if grep -Fq 'strncmp(ca_ops->name, "bbr3", 4)' net/ipv4/tcp_input.c; then
  echo "FAIL: BBRv3 name-compare loss hook remains"; exit 1
fi
# --- end bbr3 source checks

CLANG_DIR=$HOME/.cache/llvm-18.1.8-x86_64/extracted
PRE=$HOME/Downloads/rea-lk-analysis/rmx3997-custom-gki-build/kernel/prebuilts
HOSTCLANG=$PRE/clang/host/linux-x86/clang-r450784e
BT=$PRE/kernel-build-tools/linux-x86
SYSROOT=$PRE/ndk-r23/toolchains/llvm/prebuilt/linux-x86_64/sysroot
OUT=$STAGE/out

for d in "$CLANG_DIR/bin" "$HOSTCLANG/bin" "$BT/bin" "$SYSROOT"; do
  test -d "$d" || { echo "FAIL: missing toolchain directory ${d/#$HOME/\~}"; exit 1; }
done

# Do not overlap Full-LTO links with other kernel builds on this host.
deadline=$((SECONDS + 1800))
while :; do
  avail=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
  peers=$(pgrep -x ld.lld | wc -l || true)
  if [ "$avail" -ge $((22 * 1024 * 1024)) ] && [ "$peers" -eq 0 ]; then break; fi
  echo "waiting for host capacity: MemAvailable=$((avail / 1024 / 1024))GiB ld.lld=$peers"
  [ "$SECONDS" -lt "$deadline" ] || { echo 'FAIL: host busy for 30 min; no build started'; exit 1; }
  sleep 30
done

mkdir -p "$OUT" "$STAGE/tmp" "$STAGE/pycache"
export BRANCH=android13-5.15 KMI_GENERATION=8 LC_ALL=C TZ=UTC
export KBUILD_BUILD_HOST=build-host KBUILD_BUILD_USER=build-user KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP='Tue Oct 13 20:28:27 UTC 2026' SOURCE_DATE_EPOCH=1791923307
# CFI/UBSAN check data embeds source paths that -fmacro-prefix-map does not
# remap; strip the source directory (and the leading root) from them.
STRIP=$(( $(printf %s "$SRC" | tr -cd / | wc -c) + 1 ))
export KCFLAGS=" -D__ANDROID_COMMON_KERNEL__ -fsanitize-undefined-strip-path-components=$STRIP"
export HOSTCFLAGS="-I$BT/include"
export HOSTLDFLAGS="-L$BT/lib64 -Wl,-rpath,$BT/lib64 -fuse-ld=lld --rtlib=compiler-rt"
export USERCFLAGS="--target=aarch64-linux-android31 --sysroot=$SYSROOT -Wno-unused-function"
export USERLDFLAGS="-fuse-ld=lld --rtlib=compiler-rt --target=aarch64-linux-android31 -resource-dir=$HOSTCLANG/lib64/clang/14.0.7 --unwindlib=none"
export PATH="$CLANG_DIR/bin:$HOSTCLANG/bin:$BT/bin:/usr/bin:/bin"
export TMPDIR=$STAGE/tmp PYTHONPYCACHEPREFIX=$STAGE/pycache

MAKEVARS=(-C "$SRC" O="$OUT" ARCH=arm64 LLVM=1 LLVM_IAS=1
  CROSS_COMPILE=aarch64-linux-gnu- CROSS_COMPILE_COMPAT=arm-linux-gnueabi-
  HOSTCC="$HOSTCLANG/bin/clang" HOSTCXX="$HOSTCLANG/bin/clang++"
  PAHOLE="$BT/bin/pahole" LD="$CLANG_DIR/bin/ld.lld --threads=1")
# make runs in rmx3997/ci/sandbox.sh: only the source tree and the toolchain
# inputs (read-only) and the stage's out/, tmp/ and pycache/ (writable) are
# reachable; no home directory, credentials, docker socket or network.
SANDBOX=(bash rmx3997/ci/sandbox.sh --ro "$SRC" --ro "$CLANG_DIR" --ro "$HOSTCLANG" --ro "$BT" --ro "$SYSROOT"
  --rw "$OUT" --rw "$STAGE/tmp" --rw "$STAGE/pycache" --)

{
  echo "clang: $("$CLANG_DIR/bin/clang" --version | head -1)"
  echo "ld.lld: $("$CLANG_DIR/bin/ld.lld" --version | head -1)"
  echo "host clang: $("$HOSTCLANG/bin/clang" --version | head -1)"
  echo "pahole: $("$BT/bin/pahole" --version)"
  echo "jobs: $JOBS"
} | tee "$STAGE/toolchain.txt"

cp rmx3997/config/production.config "$OUT/.config"
"${SANDBOX[@]}" make "${MAKEVARS[@]}" olddefconfig > "$STAGE/olddefconfig.log" 2>&1
if [ "${RMX_REFRESH_CONFIG:-0}" = 1 ]; then
  # Upstream candidates: accept olddefconfig when it only adds new symbols.
  python3 -I rmx3997/ci/rmx_ci.py refresh-config --out "$OUT"
  exit 0
fi
python3 -I rmx3997/ci/rmx_ci.py config --out "$OUT"

set +e
systemd-run --user --scope --quiet --collect \
  --unit="rmx3997-ci-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}" \
  -p MemoryHigh=12G -p MemoryMax=16G -p MemorySwapMax=24G -- \
  python3 -I rmx3997/development/resource-guard.py \
    --log "$STAGE/build.log" --result "$STAGE/build-execution.json" -- \
    "${SANDBOX[@]}" make "${MAKEVARS[@]}" -j"$JOBS" Image modules
rc=$?
set -e
# --- build summary (exercised by rmx3997/ci/test_ci.py)
# No execution record means systemd-run or the guard failed before the build;
# keep the real exit code and whatever log exists instead of a JSON traceback.
if [ -f "$STAGE/build-execution.json" ]; then
  python3 -I - "$STAGE/build-execution.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
print('build: exit=%s aborted=%s reason=%s min_MemAvailable_GiB=%s' % (
    r.get('exit_code'), r.get('aborted'), r.get('reason'),
    round((r.get('minimum_actual_MemAvailable_bytes') or 0) / 2**30, 2)))
EOF
else
  echo "build: no execution record (systemd-run or resource guard failed to start)"
fi
if [ "$rc" -ne 0 ]; then
  echo "FAIL: build exited $rc; last log lines:"
  if [ -f "$STAGE/build.log" ]; then
    tail -n 60 "$STAGE/build.log" | sed "s#$SRC#.#g; s#$HOME#~#g"
  fi
  exit "$rc"
fi
# --- end build summary
cat "$OUT/include/config/kernel.release"
