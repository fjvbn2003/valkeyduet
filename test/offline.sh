#!/bin/bash
# Export a private tag, remove just that tag, then load and boot the pair.
# The original image and other users' tags stay in the local image cache.
set -u
cd "$(dirname "$0")/.." || exit 2
. test/lib.sh
F=$WORK/valkeyduet-image.tar

echo "valkeyduet offline check: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
rig_down; mkdir -p "$WORK"
ID=$($CT image inspect --format '{{.Id}}' "$IMG" 2>/dev/null); ID=${ID#sha256:}
[ -n "$ID" ] || { echo "the image $IMG is not on this host; nothing to check"; exit 2; }
original=$IMG
IMG=$(sandbox_image) || exit 2
export VALKEYDUET_IMAGE=$IMG
echo "== bundle"
rm -f "$F" "$F.sha256"
t0=$(ms); out=$($V bundle --out "$F"); rc=$?; t=$(( $(ms) - t0 ))
echo "$out" | sed "s#$WORK#.work#g; s/^/  | /"
[ $rc = 0 ] && [ -s "$F" ] && ok "bundle wrote the file in $t ms" || { bad "bundle (rc=$rc)"; echo "== result: $PASS ok, $FAIL failed"; exit 1; }

echo "== remove the private test tag"
$CT image rm "$IMG" >/dev/null || exit 1
if $CT image inspect "$IMG" >/dev/null 2>&1; then
  bad "test tag is still present"
  exit 1
fi
original_id=$($CT image inspect --format '{{.Id}}' "$original")
[ "${original_id#sha256:}" = "$ID" ] && ok "original image retained, test tag absent" || exit 1
echo "== load"
t0=$(ms); out=$($V load "$F" 2>&1); rc=$?; t=$(( $(ms) - t0 ))
echo "$out" | sed 's/^/  | /'
NEW=$($CT image inspect --format '{{.Id}}' "$IMG" 2>/dev/null); NEW=${NEW#sha256:}
if [ $rc = 0 ] && [ "$NEW" = "$ID" ]; then ok "load brought the image back in $t ms; its id is the one that was saved"
else bad "load (rc=$rc, id now ${NEW:-none}, was $ID)"; echo "== result: $PASS ok, $FAIL failed"; exit 1; fi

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
