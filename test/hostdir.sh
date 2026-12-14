#!/bin/bash
# One check that test/scenarios.sh does not make: a node that keeps its data in a
# host directory (`--data /absolute/path`) instead of a named volume. The README's
# quick start uses a host directory, so this is run and its output kept in
# test/results/ next to the scenario logs.
#
# Node B is replaced by one whose data directory is .work/data-b. It must copy
# the data from A, come back as a replica with its data after the container is
# removed and created again on the same directory, and remember a role change.
set -u
cd "$(dirname "$0")/.." || exit 2
. test/lib.sh
D=$WORK/data-b

# Valkey inside the container runs as its own user, so the files in the directory
# do not belong to the user who started the test. Remove them the way each runtime allows.
hostdir_rm() {
  [ -d "$D" ] || return 0
  rm -rf "$D" 2>/dev/null && return 0
  if [ "$CT" = podman ]; then $CT unshare rm -rf "$D"
  else $CT run --rm --name ${RIG}-try --entrypoint sh -v "$D:/d" "$IMG" -c 'find /d -mindepth 1 -delete' && rmdir "$D"; fi
}
# node B with the rig's options, but its data in the host directory.
# node_opts prints a list of options, which has to be split into words.
# shellcheck disable=SC2046
up_b_hostdir() { $V up --role replica $(node_opts b | sed "s#--data ${RIG}-b-data#--data $D#") "$@"; }

echo "valkeyduet host-directory check: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
[ "$(uname -s)" = Linux ] && echo "# SELinux: $(getenforce 2>/dev/null || echo 'no getenforce here')"
hostdir_rm
rig_up || { echo "rig failed"; exit 2; }
image_header
fill a 10000 base:; same_offset 10

echo "== node B on a host directory"
Vb down >/dev/null; $CT volume rm ${RIG}-b-data >/dev/null
mkdir -p "$D"
up_b_hostdir --dry-run | sed -n '2p' | grep -o -- "-v [^ ]*data-b[^ ]*" | sed "s#$WORK#.work#; s/^/  the data mount as \`up\` passes it to the runtime: /"
out=$(up_b_hostdir 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
[ $rc = 0 ] && [ "$(q b dbsize)" = 10000 ] && ok "up with --data as a host directory started the replica and it copied the 10000 keys" || bad "up with a host directory (rc=$rc, keys on B: $(q b dbsize))"
wait_healthy && ok "status HEALTHY on both nodes" || bad "not healthy"
check "verify says IDENTICAL" Va verify --wait 30
if [ "$(uname -s)" = Linux ]; then
  echo "  the directory on the host: owner $(stat -c '%u:%g' "$D"), mode $(stat -c '%a' "$D"), SELinux context $(stat -c '%C' "$D" 2>/dev/null || echo none); $(find "$D" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ') entries visible to the user who started it"
else
  echo "  the directory on the host holds $(find "$D" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' ') entries visible to the user who started it"
fi
echo "  inside the container: $($CT exec ${RIG}-b sh -c 'ls -A /data | tr "\n" " "; stat -c "(owner of /data: %U, mode %a)" /data')"

echo "== the container is removed and created again on the same directory"
f=$(inf a sync_full); p=$(inf a sync_partial_ok)
Vb down >/dev/null
fill a 100 while-b-was-gone:
out=$(up_b_hostdir 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
wait_healthy
[ $rc = 0 ] && [ "$(role b)" = slave ] && [ "$(q b dbsize)" = 10100 ] && ok "up found the role and the data in the directory: B is a replica again and has its old keys and the 100 written meanwhile ($(resync_kind a "$f" "$p"))" || bad "second up on the same directory (rc=$rc, B: $(role b), $(q b dbsize) keys)"
check "verify says IDENTICAL" Va verify --wait 30

echo "== a role change is remembered in the directory"
out=$(Va switch); rc=$?; echo "$out" | sed 's/^/  | /'
[ $rc = 0 ] && [ "$(role b)" = master ] && ok "switch: the host-directory node is the primary" || bad "switch (rc=$rc)"
[ "$(q b set written-on-b 1)" = OK ] && $P until a 30 1 get written-on-b >/dev/null && ok "a write on the host-directory node reaches A" || bad "B -> A"
Vb down >/dev/null; out=$(up_b_hostdir 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
wait_healthy
[ $rc = 0 ] && [ "$(role b)" = master ] && [ "$(role a)" = slave ] && [ "$(q b dbsize)" = 10101 ] && ok "container removed and created again with --role replica: the directory says primary, and it is the primary, with all 10101 keys" || bad "role after re-creation (rc=$rc, B: $(role b), $(q b dbsize) keys)"
check "verify says IDENTICAL" Va verify --wait 30

echo "== result: $PASS ok, $FAIL failed"
rig_down
hostdir_rm && echo "# the host directory was removed" || echo "# could not remove the host directory"
rig_clean
[ $FAIL = 0 ]
