#!/bin/bash
# What a server without a registry goes through: the image arrives as a file.
#
# THIS SCRIPT REMOVES THE VALKEY IMAGE FROM THIS HOST and loads it back from the
# file `valkeyduet bundle` wrote. test/scenarios.sh (t12) only loads the file on
# top of an image that is already there; this is the check that a host which
# does not have the image can start a pair from the file alone.
#
# It refuses to run while a container other than the rig's own uses the image.
# If the load fails, the file is kept and the script says how to load it by hand.
set -u
cd "$(dirname "$0")/.." || exit 2
. test/lib.sh
F=$WORK/valkeyduet-image.tar

echo "valkeyduet offline check: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
rig_down; mkdir -p "$WORK"
ID=$($CT image inspect --format '{{.Id}}' "$IMG" 2>/dev/null); ID=${ID#sha256:}
[ -n "$ID" ] || { echo "the image $IMG is not on this host; nothing to check"; exit 2; }
users=$($CT ps -a --filter "ancestor=$IMG" --format '{{.Names}}' | tr '\n' ' ')
[ -z "$users" ] || { echo "containers use the image ($users); not removing it"; exit 2; }
# every name the image has on this host, to put the other ones back afterwards
NAMES=$($CT image inspect --format '{{range .RepoTags}}{{.}} {{end}}' "$IMG")
echo "# image before: id sha256:$ID, names: $NAMES"

echo "== bundle"
rm -f "$F" "$F.sha256"
t0=$(ms); out=$($V bundle --out "$F"); rc=$?; t=$(( $(ms) - t0 ))
echo "$out" | sed "s#$WORK#.work#g; s/^/  | /"
[ $rc = 0 ] && [ -s "$F" ] && ok "bundle wrote the file in $t ms" || { bad "bundle (rc=$rc)"; echo "== result: $PASS ok, $FAIL failed"; exit 1; }

echo "== the image is removed from this host"
# NAMES is a list of image names, one argument each.
# shellcheck disable=SC2086
$CT rmi $NAMES >/dev/null 2>&1
if $CT image inspect "$IMG" >/dev/null 2>&1 || $CT image inspect "sha256:$ID" >/dev/null 2>&1; then
  bad "the image is still here; the check below would prove nothing"
else ok "neither the name nor the id is known to the runtime any more"; fi
$V version --name vd-none | sed 's/^/  | /'

echo "== load"
t0=$(ms); out=$($V load "$F" 2>&1); rc=$?; t=$(( $(ms) - t0 ))
echo "$out" | sed 's/^/  | /'
NEW=$($CT image inspect --format '{{.Id}}' "$IMG" 2>/dev/null); NEW=${NEW#sha256:}
if [ $rc = 0 ] && [ "$NEW" = "$ID" ]; then ok "load brought the image back in $t ms; its id is the one that was saved"
else bad "load (rc=$rc, id now ${NEW:-none}, was $ID). The file is kept: $CT load -i $F"; echo "== result: $PASS ok, $FAIL failed"; exit 1; fi
for n in $NAMES; do $CT image inspect "$n" >/dev/null 2>&1 || $CT tag "$IMG" "$n"; done

echo "== a pair started from the loaded image"
rig_up && ok "two nodes started (primary in $T_UP_A ms, replica in $T_UP_B ms)" || bad "the pair did not start"
image_header
fill a 1000 base:; same_offset 10
check "status says HEALTHY" Va status
out=$(Va verify --wait 30) && ok "verify: $out" || bad "verify: $out"
check "switch works" Va switch
Va version | sed 's/^/  | /'

echo "== result: $PASS ok, $FAIL failed"
rm -f "$F" "$F.sha256"
rig_clean
[ $FAIL = 0 ]
