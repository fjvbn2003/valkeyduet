#!/bin/bash
# The operator's sequence from examples/README.md, run for real on the one-host rig
# (two containers, vd-a and vd-b), printing each command and what it answered.
# The output of a run is kept in test/results/ and quoted in examples/README.md,
# so the examples show answers the tool really gave.
#
# The commands are printed the way an operator types them. The rig adds its own
# options (container name, networks, config directory, published port).
set -u
cd "$(dirname "$0")/.." || exit 2
. test/lib.sh

# run NODE COMMAND ARGS...: print the command, run it on that node, print the answer and the exit status
run() {
  local n=$1 c=$2 rc; shift 2
  echo "[server $n]\$ valkeyduet $c${*:+ $*}"
  if [ "$n" = 1 ]; then Va "$c" "$@" 2>&1 | sed 's/^/    /'; else Vb "$c" "$@" 2>&1 | sed 's/^/    /'; fi
  rc=${PIPESTATUS[0]}; echo "    [exit $rc]"
}
# up NODE ROLE: the real `valkeyduet up` with the rig's options
up() {
  local n=$1 r=$2 l=a rc; shift 2; [ "$n" = 2 ] && l=b
  echo "[server $n]\$ valkeyduet up --role $r --peer SERVER-$((3 - n)) --announce SERVER-$n --secret-file duet.secret${*:+ $*}"
  node_up $l "$r" "$@" 2>&1 | sed 's/^/    /'
  rc=${PIPESTATUS[0]}; echo "    [exit $rc]"
  [ "$rc" = 0 ] || exit 1
}
note() { echo; echo "## $*"; }

echo "valkeyduet walkthrough: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
rig_down; mkdir -p "$WORK"
$CT network create --subnet $LINK_SUBNET ${RIG}-link >/dev/null || exit 2
$CT network create ${RIG}-lan-a >/dev/null || exit 2
$CT network create ${RIG}-lan-b >/dev/null || exit 2

note "0. the image as a file, for servers that cannot pull"
rm -f "$WORK/valkeyduet-image.tar" "$WORK/valkeyduet-image.tar.sha256"
echo "[a machine that has the image]\$ valkeyduet bundle"
(cd "$WORK" && $V bundle 2>&1 | sed "s#$WORK/##g; s/^/    /"; echo "    [exit ${PIPESTATUS[0]}]")
echo "[server 1]\$ valkeyduet load valkeyduet-image.tar    # the same on server 2"
(cd "$WORK" && $V load valkeyduet-image.tar 2>&1 | sed 's/^/    /'; echo "    [exit ${PIPESTATUS[0]}]")
rm -f "$WORK/valkeyduet-image.tar" "$WORK/valkeyduet-image.tar.sha256"

note "1. one secret for both servers"
echo "[server 1]\$ (umask 077; valkeyduet secret > duet.secret)    # then copy the file to server 2"
(umask 077; $V secret > "$WORK/secret"); echo "    (the secret is $(wc -c < "$WORK/secret" | tr -d ' ') bytes with its line end; it is not printed here)"

note "2. the first server, as the primary"
up 1 primary
run 1 status --timeout 3

note "3. the second server, as the replica"
up 2 replica
wait_healthy
run 1 status
run 2 status
run 1 verify
run 1 version
image_header

note "4. writes go to the primary; the replica has them and refuses writes of its own"
run 1 cli set greeting hello
run 2 cli get greeting
run 2 cli set greeting changed

note "5. planned maintenance of server 1: exchange the roles first"
run 1 switch
run 1 status
run 1 cli set greeting again
run 2 cli set greeting from-server-2
echo "[server 1]\$ $CT restart valkeyduet    # the maintenance"; $CT restart -t 20 ${RIG}-a >/dev/null; wait_healthy
run 1 status

note "6. the primary (server 2) dies"
echo "[server 2]\$ $CT kill valkeyduet    # stands in for a server that lost power"; $CT kill -s KILL ${RIG}-b >/dev/null; sleep 2
run 1 status --timeout 3
run 1 promote
[ "$($CT inspect -f '{{.State.Running}}' "$RIG-b")" = false ] || exit 1
echo "[server 1] lab fence verified, server 2 is stopped"
(umask 077; run 1 promote --plan > "$WORK/plan")
sed 's/^    Confirmation code: .*/    Confirmation code: [private]/' "$WORK/plan"
code=$(sed -n 's/^    Confirmation code: //p' "$WORK/plan")
[ -n "$code" ] || exit 1
run 1 promote --accept-data-loss --confirm "$code" --peer-fenced LAB-01 |
  sed 's/--confirm [0-9a-f][0-9a-f]*/--confirm "$CODE"/'
unset code
rm -f "$WORK/plan"
[ "$(role a)" = master ] || exit 1
run 1 cli set order:1 taken-by-server-1-after-the-promote

note "7. inspect the old primary on loopback, then rejoin and restore normal access"
run 2 down
up 2 primary --for-rejoin
run 2 status
run 2 cli set order:2 simulated-divergence-on-loopback
run 2 rejoin
run 2 rejoin --yes
[ "$(role b)" = slave ] || exit 1
run 2 down
up 2 replica
run 2 status
run 2 verify --wait 30
run 2 cli exists order:2
echo "[server 2]\$ $CT exec valkeyduet ls /data/valkeyduet-backup"; $CT exec ${RIG}-b ls /data/valkeyduet-backup | sed 's/^/    /'

note "8. server 2 loses its data and is filled again from server 1"
echo "[server 2]\$ valkeyduet down"; Vb down | sed 's/^/    /'
echo "[server 2]\$ $CT volume rm valkeyduet-data"; $CT volume rm ${RIG}-b-data >/dev/null
up 2 replica
wait_healthy
run 2 status
run 2 verify --wait 30

note "9. taking the pair down"
echo "[server 1]\$ valkeyduet down"; Va down | sed 's/^/    /'
echo "[server 2]\$ valkeyduet down"; Vb down | sed 's/^/    /'
rig_clean
echo "# walkthrough finished"
