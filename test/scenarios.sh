#!/bin/bash
# Failure scenarios for valkeyduet. Every number printed here was measured by this run.
# Usage: test/scenarios.sh [t01 t02 ...]   (default: all)
# Every scenario builds its own pair, so any of them can be run alone and in any order.
set -u
cd "$(dirname "$0")/.." || exit 2
# Check the whole selection before creating a sandbox or contacting the runtime.
scenarios=(t01 t02 t03 t04 t05 t06 t07 t08 t09 t10 t11 t12 t13 t14 t15 t16 t17 t18 t19)
[ "$#" -gt 0 ] || set -- "${scenarios[@]}"
for requested in "$@"; do
  found=0
  for available in "${scenarios[@]}"; do
    if [ "$requested" = "$available" ]; then found=1; break; fi
  done
  [ "$found" = 1 ] || { echo "unknown scenario: $requested" >&2; exit 2; }
done
. test/lib.sh

# fresh [options for `valkeyduet up`]: a new pair, A primary and B replica
fresh() { UP_EXTRA="$*"; rig_up || { bad "could not build the pair ($*)"; return 1; }; }
J() { jf "$2" < "$WORK/$1.json"; }

t01() { echo "== t01 start, join, and how long one write takes to reach the replica"
  local out rc j i c t0 t n mem
  fresh || return
  echo "  | $(cat "$WORK/up-a.out")"
  echo "  | $(cat "$WORK/up-b.out")"
  echo "  the two \`valkeyduet up\` commands took $T_UP_A ms (primary) and $T_UP_B ms (replica), python and container start included"
  check "status says HEALTHY on the primary" Va status
  check "status says HEALTHY on the replica" Vb status
  local report probe_rc anchor
  anchor=$(q a info commandstats | grep '^cmdstat_publish:' | cut -d, -f1)
  report=$(Va check --json); probe_rc=$?
  if [ "$probe_rc" = 0 ] && echo "$report" | python3 -c '
import json, sys
r = json.load(sys.stdin)
sys.exit(0 if r["healthy"] and all(r["nodes"].values()) and not r["reasons"]
         and r["metrics"]["lag_bytes"] >= 0 else 1)'; then
    ok "read-only check reports both nodes and lag_bytes"
  else bad "check --json: $report (rc=$probe_rc)"; fi
  report=$(Vb check --prometheus); probe_rc=$?
  [ "$probe_rc" = 0 ] && echo "$report" | grep -Fxq 'duet_healthy{tool="valkeyduet"} 1' && ok "healthy Prometheus sample" || bad "check --prometheus: $report"
  [ -n "$anchor" ] && [ "$anchor" = "$(q a info commandstats | grep '^cmdstat_publish:' | cut -d, -f1)" ] && ok "check did not write a canary" || bad "check changed the canary"
  Va status | sed 's/^/  | /'
  j=$(Va status --json); c=$(inf a valkey_version)
  [ -n "$c" ] && [ "$(echo "$j" | jf this.version)" = "$c" ] && [ "$(echo "$j" | jf peer.version)" = "$(inf b valkey_version)" ] && ok "status shows the Valkey version of both nodes (A $c, B $(inf b valkey_version))" || bad "status --json versions: $j"
  out=$(Va version); echo "$out" | sed 's/^/  | /'
  echo "$out" | grep -q "^valkeyduet $TOOL_VERSION\$" && echo "$out" | grep -q "^image id   sha256:[0-9a-f]\{64\}\$" && echo "$out" | grep -q "^server     Valkey $c\$" && ok "version prints the tool version, the image id and the server version" || bad "version output"
  out=$(q b set x 1); case "$out" in READONLY*) ok "the replica refuses writes: $out";; *) bad "a write on the replica: $out";; esac
  j=$($P lag a b 50) || { bad "replication timing probe failed"; return; }
  echo "$j" > "$WORK/lag.json"
  echo "  50 single writes on A: readable on B after $(J lag readable_on_replica_ms.median) ms (median; $(J lag readable_on_replica_ms.min) to $(J lag readable_on_replica_ms.max)); SET then WAIT 1 returned after $(J lag set_plus_wait1_ms.median) ms (median; $(J lag set_plus_wait1_ms.min) to $(J lag set_plus_wait1_ms.max)); one round trip through valkey-cli alone costs $(J lag one_round_trip_ms) ms"
  c=; for i in 1 2 3 4 5; do c="$c $(Va status | sed -n 's/^a write here reaches the peer *\([0-9.]*\) ms.*/\1/p')"; done
  echo "  status on the primary, \"a write here reaches the peer\", 5 runs (ms):$c"
  c=; for i in 1 2 3 4 5; do c="$c $(Vb status | sed -n 's/^this node has the primary.s writes *yes (checked in \([0-9.]*\) ms.*/\1/p')"; done
  echo "  status on the replica, \"this node has the primary's writes\", 5 runs (ms):$c"
  t0=$(ms); fill a 200000 k:; t=$(( $(ms) - t0 ))
  n=$($P until b 120 200000 dbsize) && ok "200000 keys written by one script on A in $t ms; all on B $n ms after the script returned" || bad "bulk write did not arrive"
  q a eval "redis.call('SET', 'big', string.rep('x', 8388608)) return 1" 0 >/dev/null
  n=$($P until b 60 8388608 strlen big) && ok "one 8 MiB value complete on B $n ms after the write returned" || bad "8 MiB value"
  t0=$(ms); out=$(Va verify --wait 10); rc=$?
  [ $rc = 0 ] && ok "verify: $out, compared in $(( $(ms) - t0 )) ms" || bad "verify: $out"
  mem=$(inf a used_memory_human)
  echo "  memory of the two containers with 200001 keys, as the runtime reports it: $($CT stats --no-stream --format '{{.Name}} {{.MemUsage}}' ${RIG}-a ${RIG}-b 2>/dev/null | tr '\n' ';')"
  $CT rm -f ${RIG}-b >/dev/null; $CT volume rm ${RIG}-b-data >/dev/null
  t0=$(ms); node_up b replica > "$WORK/up-b.out" 2>&1; t=$(( $(ms) - t0 ))
  [ "$(q b dbsize)" = 200001 ] && ok "an empty replica joined a primary holding 200001 keys ($mem in memory): \`up\` returned after $t ms with all keys copied" || bad "join with data: $(cat "$WORK/up-b.out")"
  check "verify says IDENTICAL" Va verify --wait 30
  echo "repl-diskless-sync-delay 5" > "$WORK/delay.conf"
  fresh --extra-config "$WORK/delay.conf" || return
  # An admin login failure is not evidence of a dead primary. The existing
  # replication socket remains authenticated when a new login is refused.
  q a acl setuser valkeyduet off >/dev/null
  if [ "$(inf b master_link_status)" = up ]; then
    out=$(Vb promote --accept-data-loss 2>&1); rc=$?
    [ $rc = 1 ] && [ "$(role b)" = slave ] && ok "a live replication link vetoes a blind promote" || bad "unexpected promotion: $out"
  else
    bad "replication socket dropped before the probe"
  fi
  q a acl setuser valkeyduet on >/dev/null
  echo "  with Valkey's own default (repl-diskless-sync-delay 5) instead of valkeyduet's 0: replica \`up\` took $T_UP_B ms on an empty pair"
}

# report_load NAME PREFIX NODE: what the writing client saw, and whether NODE holds every acknowledged write
report_load() {
  local pr
  echo "  client: $(J "$1" acked) writes acknowledged ($(J "$1" acked_per_s)/s); between two acknowledgements $(J "$1" median_gap_ms) ms normally, $(J "$1" max_gap_ms) ms at the longest; errors seen: $(J "$1" errors), the first: $(J "$1" first_error)"
  pr=$($P present "$3" "$2" "$WORK/$1.ack")
  [ "$(echo "$pr" | jf missing)" = 0 ] && ok "all $(echo "$pr" | jf acked) acknowledged writes are on the new primary" || bad "$(echo "$pr" | jf missing) of $(echo "$pr" | jf acked) acknowledged writes are missing on the new primary"
}

t02() { echo "== t02 planned switch while a client is writing"
  local out rc c i
  fresh || return
  fill a 10000 base:; same_offset 10
  c=; for i in 1 2 3 4; do c="$c $(Va switch | sed -n 's/^switched in \([0-9]*\) ms.*/\1/p')"; sleep 2; done
  echo "  four switches with no client writing, time from the command until the other node was primary (ms):$c"
  [ "$(role a)" = master ] && [ "$(role b)" = slave ] || bad "roles after four idle switches: A=$(role a), B=$(role b)"
  $P load --node a --follow --seconds 8 --prefix w1: --out "$WORK/t02a.ack" > "$WORK/t02a.json" &
  sleep 3; out=$(Va switch); rc=$?; wait
  echo "$out" | sed 's/^/  | /'
  [ $rc = 0 ] && [ "$(role a)" = slave ] && [ "$(role b)" = master ] && ok "switch run on the primary: B is the primary now, A follows it" || bad "switch on the primary (rc=$rc, A=$(role a), B=$(role b))"
  report_load t02a w1: b
  check "verify says IDENTICAL" Va verify --wait 30
  $CT restart -t 20 ${RIG}-a >/dev/null; wait_healthy || { bad "replica restart"; return; }
  $CT restart -t 20 ${RIG}-b >/dev/null; wait_healthy
  [ "$(role a)" = slave ] && [ "$(role b)" = master ] && ok "both containers restarted: the exchanged roles were remembered" || bad "roles after restart: A=$(role a), B=$(role b)"
  $P load --node b --follow --seconds 8 --prefix w2: --out "$WORK/t02b.ack" > "$WORK/t02b.json" &
  sleep 3; out=$(Va switch); rc=$?; wait
  echo "$out" | sed 's/^/  | /'
  [ $rc = 0 ] && [ "$(role a)" = master ] && [ "$(role b)" = slave ] && ok "switch run on the replica: A is the primary again" || bad "switch on the replica (rc=$rc, A=$(role a), B=$(role b))"
  report_load t02b w2: a
  check "verify says IDENTICAL" Va verify --wait 30
  $P load --node a --follow --seconds 30 --prefix w3: --out "$WORK/t02c.ack" > "$WORK/t02c.json" &
  c=; for i in 1 2 3 4 5 6; do sleep 3; c="$c $(Va switch | sed -n 's/^switched in \([0-9]*\) ms.*/\1/p')"; done; wait
  echo "  six more switches under one load, time from the command until the other node was primary (ms):$c"
  [ "$(role a)" = master ] && report_load t02c w3: a
  check "verify says IDENTICAL" Va verify --wait 30
  $CT stop -t 20 ${RIG}-b >/dev/null
  out=$(Va switch 2>&1); rc=$?; echo "$out" | head -2 | cut -c1-200 | sed 's/^/  | /'
  [ $rc = 1 ] && [ "$(role a)" = master ] && ok "with the replica down, switch refuses and changes nothing" || bad "switch without a replica (rc=$rc)"
}

# kill_run LABEL CUT [load options]: SIGKILL the primary under load. CUT 0: nothing else happens first.
# CUT N: the link to the replica is cut N seconds before the kill, while the client (next to the primary)
# keeps writing. LOST = writes the client counted as acknowledged that the replica does not have.
kill_run() {
  local label=$1 cut=$2 pr; shift 2
  fresh $KILL_UP || return 1
  $P load --node a --seconds 40 --prefix w: --out "$WORK/t03.ack" "$@" > "$WORK/t03.json" &
  sleep 3
  [ "$cut" = 0 ] || { linkcut; sleep "$cut"; }
  $CT kill -s KILL ${RIG}-a >/dev/null; wait; sleep 1
  pr=$($P present b w: "$WORK/t03.ack"); LOST=$(echo "$pr" | jf missing)
  echo "  $label: $(J t03 acked) acknowledged ($(J t03 acked_per_s)/s), $LOST of them not on the replica"
}

t03() { echo "== t03 the primary is killed (SIGKILL) while a client writes"
  local i sum out rc t0
  KILL_UP=
  echo "  -- the process is killed, the link to the replica is fine until then"
  sum=0; for i in 1 2 3; do kill_run "one write at a time, run $i" 0 || return; sum=$((sum + LOST)); done
  echo "  one write at a time: $sum acknowledged writes lost in 3 runs"
  sum=0; for i in 1 2 3; do kill_run "100 writes sent at a time, run $i" 0 --pipeline 100 || return; sum=$((sum + LOST)); done
  echo "  100 writes at a time: $sum acknowledged writes lost in 3 runs"
  sum=0; for i in 1 2; do kill_run "100 kB values, 50 sent at a time, run $i" 0 --pipeline 50 --value-size 100000 || return; sum=$((sum + LOST)); done
  echo "  100 kB values: $sum acknowledged writes lost in 2 runs"
  sum=0; for i in 1 2 3; do kill_run "WAIT 1 100 after every write, run $i" 0 --wait-ms 100 || return; sum=$((sum + LOST)); done
  [ $sum = 0 ] && ok "with WAIT 1 after every write, no write the client counted as acknowledged was lost in 3 runs" || bad "WAIT 1: $sum lost"
  echo "  -- the primary first loses the link to its replica, keeps serving its client, and is killed later (the client pauses 5 ms between writes)"
  kill_run "link cut 2 s before the kill" 2 --rate 200
  [ "$LOST" -gt 0 ] && [ "$(J t03 refused)" = 0 ] && ok "every write acknowledged after the link broke is missing on the replica ($LOST writes); none was refused" || bad "expected losses after the link broke (lost $LOST, refused $(J t03 refused))"
  kill_run "link cut 2 s before the kill, WAIT 1 100 after every write" 2 --rate 200 --wait-ms 100
  [ "$LOST" = 0 ] && ok "with WAIT 1 the client was never told a write was safe when it was not: 0 lost, $(J t03 unconfirmed) writes reported as unconfirmed" || bad "WAIT 1 after link loss: $LOST lost"
  KILL_UP=--require-replica
  kill_run "--require-replica, link cut 15 s before the kill" 15 --rate 200
  echo "  --require-replica: the primary went on accepting for about $(python3 -c "print(round($LOST / $(J t03 acked_per_s), 1))") s after the link broke ($LOST writes, all missing on the replica), then refused $(J t03 refused) writes: $(J t03 first_error)"
  [ "$(J t03 refused)" -gt 0 ] && [ "$LOST" -gt 0 ] && ok "--require-replica limits the loss to the writes of the first seconds (max-lag 10); it does not prevent it" || bad "--require-replica run: lost $LOST, refused $(J t03 refused)"
  KILL_UP=
  echo "  -- promote"
  fresh || return
  fill a 1000 base:; same_offset 10; $CT kill -s KILL ${RIG}-a >/dev/null; sleep 1
  out=$(Vb status 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 1 ] && ok "status on the replica says DEGRADED" || bad "status with the primary dead"
  Vb promote > "$WORK/promote.out" 2>&1; rc=$?
  [ $rc = 1 ] && [ "$(role b)" = slave ] && ok "promote without --accept-data-loss explains the risk and changes nothing" || bad "promote without the option (rc=$rc)"
  out=$(Vb promote --accept-data-loss 2>&1); rc=$?
  [ "$rc" = 1 ] && [ "$(role b)" = slave ] && ok "loss acceptance alone cannot promote" || bad "blind promotion: $out"
  t0=$(ms); out=$(recover_b 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 0 ] && [ "$(role b)" = master ] && [ "$(q b set after-promote 1)" = OK ] && ok "confirmed recovery: the replica is a primary and accepts writes ($(( $(ms) - t0 )) ms for the command, most of it the wait for the dead peer to answer)" || bad "promote (rc=$rc)"
}

# Only for disposable tests. Verify A is stopped independently of the link
# and exercise both steps of the operator workflow in separate processes.
recover_b() {
  local plan code
  [ "$($CT inspect -f '{{.State.Running}}' "$RIG-a")" = false ] || { echo "A is not fenced"; return 1; }
  plan=$(Vb promote --plan "$@") || return 1
  code=$(echo "$plan" | sed -n 's/^Confirmation code: //p')
  [ -n "$code" ] && Vb promote --confirm "$code" --peer-fenced "test-$RIG" --accept-data-loss "$@"
}

# A network disconnect may leave the replication socket up until repl-timeout.
# Model a fenced primary and wait for B to detect the outage before promotion.
promote_disconnected() {
  local i
  for i in $(seq 30); do
    if [ "$(inf b master_link_status)" = down ]; then
      recover_b >/dev/null && return 0
      bad "promotion after isolation"
      return 1
    fi
    sleep 1
  done
  bad "the replica did not detect link loss"
  return 1
}

# look_inside FILE: load a snapshot from A's data volume in a scratch server; prints "KEYS EXISTS(only-a:1)"
look_inside() {
  $CT run --rm --network none --name ${RIG}-look --entrypoint sh -v ${RIG}-a-data:/d:ro "$IMG" -c "cp /d/valkeyduet-backup/$1 /tmp/dump.rdb && cd /tmp && valkey-server --port 7000 --dir /tmp --save '' --daemonize yes --logfile /tmp/log >/dev/null && sleep 1 && echo \$(valkey-cli -p 7000 dbsize) \$(valkey-cli -p 7000 exists only-a:1)" 2>&1
}

refused_start() {
  local state
  for _ in $(seq 1 60); do
    state=$($CT inspect --format '{{.State.Status}} {{.State.ExitCode}}' "$RIG-a" 2>/dev/null) || return 1
    if [ "$state" = "exited 78" ]; then
      $CT logs "$RIG-a" 2>&1 | grep -q 'valkeyduet: not starting' && return 0
    fi
    sleep 0.2
  done
  $CT logs --tail 3 "$RIG-a" 2>&1 | cut -c1-160 >&2
  return 1
}

open_returning_primary() {
  Va down >/dev/null && node_up a primary --for-rejoin || { bad "isolated recovery start"; return 1; }
  if [ -n "$($CT port "$RIG-a")" ] || [ "$(q a CONFIG GET bind | tail -1)" != 127.0.0.1 ]; then
    bad "an isolated recovery container must have no published ports and bind only loopback"
    return 1
  fi
  ok "returning data available only on container loopback"
}

t04() { echo "== t04 stale primary restart is blocked, then local inspection and rejoin"
  local out rc lost only ka kb f t0
  fresh || return
  fill a 1000 base:; same_offset 10
  $P load --node a --seconds 30 --pipeline 100 --prefix w: --out "$WORK/t04.ack" > "$WORK/t04.json" &
  sleep 2; $CT kill -s KILL ${RIG}-a >/dev/null; wait; sleep 1
  lost=$($P present b w: "$WORK/t04.ack" | jf missing)
  promote_disconnected || return; fill b 30 new:
  $CT start ${RIG}-a >/dev/null
  refused_start && ok "the superseded primary cannot resume service" || { bad "unsafe stale restart"; return; }
  open_returning_primary || return
  [ "$(role a)" = master ] && [ "$(role b)" = master ] && ok "both copies still record the primary role" || bad "roles: A=$(role a) B=$(role b)"
  out=$(Va status); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 1 ] && echo "$out" | grep -q "BOTH NODES ARE PRIMARY" && ok "status names the problem" || bad "status with two primaries"
  local degraded check_rc
  degraded=$(Va check --json); check_rc=$?
  if [ "$check_rc" = 1 ] && echo "$degraded" | python3 -c '
import json, sys
r = json.load(sys.stdin)
sys.exit(0 if not r["healthy"] and "split_brain" in r["reasons"] else 1)'; then
    ok "check reports split_brain"
  else bad "expected split_brain: $degraded (rc=$check_rc)"; fi
  fill a 50 only-a:
  [ "$(q a exists only-a:1)" = 1 ] && [ "$(q b exists only-a:1)" = 0 ] && ok "the local administrator simulated 50 divergent writes while client traffic was isolated" || bad "writes on the old primary"
  ka=$(q a dbsize); kb=$(q b dbsize)
  out=$(Va rejoin); rc=$?; echo "$out" | sed 's/^/  | /'
  only=$(echo "$out" | sed -n 's/^Compared key by key: \([0-9]*\) keys exist only on this node.*/\1/p')
  [ $rc = 1 ] && [ "$(role a)" = master ] && ok "rejoin without --yes shows what would be lost and changes nothing" || bad "rejoin dry run (rc=$rc)"
  echo "  $only keys exist only on the old primary: 50 written after its return and $((only - 50)) accepted before the kill that never reached the replica (the client had counted $lost acknowledged writes as missing)"
  t0=$(ms); out=$(Va rejoin --yes --limit 0); rc=$?; echo "$out" | tail -2 | sed 's/^/  | /'
  [ $rc = 0 ] && echo "$out" | grep -q "REJOINED.*full resync" && ok "rejoin --yes: the old primary follows the new one after a full resync ($(( $(ms) - t0 )) ms for the command)" || bad "rejoin (rc=$rc)"
  check "verify says IDENTICAL" Va verify --wait 30
  [ "$(q a exists only-a:1)" = 0 ] && [ "$(q a dbsize)" = "$kb" ] && ok "the old primary holds the new primary's $kb keys; its own $only keys are gone from the pair" || bad "after rejoin: A has $(q a dbsize) keys"
  f=$($CT exec ${RIG}-a sh -c 'ls /data/valkeyduet-backup' | head -1)
  out=$(look_inside "$f")
  [ "$out" = "$ka 1" ] && ok "the snapshot rejoin kept ($f) loads in a scratch server: $ka keys, the discarded ones included" || bad "snapshot: $out (expected $ka 1)"

  degraded=$(Va check --json); check_rc=$?
  [ "$check_rc" = 1 ] && echo "$degraded" | grep -q local_only && ok "isolated replica is not ready for clients" || bad "isolated check: $degraded"
  Va down >/dev/null && node_up a replica >/dev/null && wait_healthy && ok "normal restart after rejoin" || bad "restart as replica"
  echo "  -- isolate and stop A after a partition, promote B, then rejoin old A locally"
  fresh || return
  fill a 1000 base:; same_offset 10
  linkcut
  if Vb promote --accept-data-loss --force >"$WORK/force.out" 2>&1 || [ "$(role b)" != slave ]; then
    bad "legacy --force must not bypass isolation"
    return 1
  fi
  ok "legacy --force cannot bypass isolation"
  $CT stop -t 20 "$RIG-a" >/dev/null || { bad "fencing A"; return 1; }
  promote_disconnected || return
  linkheal || { bad "reconnect test network"; return; }
  open_returning_primary || return
  out=$(Va rejoin --yes --no-diff); rc=$?
  [ $rc = 0 ] && ok "no write on the old primary during the partition: $(echo "$out" | sed -n 's/^REJOINED: //p')" || bad "rejoin after partition (rc=$rc): $out"
  fresh || return
  fill a 1000 base:; same_offset 10
  linkcut; fill a 20 late:
  $CT stop -t 20 "$RIG-a" >/dev/null || { bad "fencing A"; return 1; }
  promote_disconnected || return
  linkheal || { bad "reconnect test network"; return; }
  open_returning_primary || return
  out=$(Va rejoin --yes --no-diff); rc=$?
  [ $rc = 0 ] && ok "20 writes on the old primary during the partition: $(echo "$out" | sed -n 's/^REJOINED: //p')" || bad "rejoin after partition with writes (rc=$rc): $out"
  [ "$(q a exists late:1)" = 0 ] && ok "those 20 writes are gone from the pair (they are in the snapshot)" || bad "late writes survived"
}

# cut_run SECONDS KEYS BYTES: cut the link, write KEYS values of BYTES on the primary, wait, reconnect.
# Leaves CUT_MS (until the replica has every key) and CUT_KIND (partial or full resync).
cut_run() {
  local secs=$1 keys=$2 size=$3 f p want st
  f=$(inf a sync_full); p=$(inf a sync_partial_ok)
  linkcut
  q a eval "local v = string.rep('x', tonumber(ARGV[2])) for i = 1, tonumber(ARGV[1]) do redis.call('SET', 'cut' .. ARGV[3] .. ':' .. i, v) end return 1" 0 "$keys" "$size" "$secs" >/dev/null
  sleep "$secs"
  st="the replica calls its link $(inf b master_link_status), the primary counts $(inf a connected_slaves) replica(s)"
  want=$(q a dbsize)
  [ "$(q b dbsize)" != "$want" ] || bad "rig: the replica received data during the cut; the cut did not cut"
  linkheal
  CUT_MS=$($P until b 180 "$want" dbsize) || { bad "replica not complete 180 s after a $secs s cut"; return 1; }
  CUT_KIND=$(resync_kind a "$f" "$p")
  echo "  cut for $secs s, $keys values of $size bytes written meanwhile. At the end of the cut $st. Replica complete $CUT_MS ms after the link returned ($CUT_KIND)"
}

t05() { echo "== t05 the link between the nodes is cut for 15 s and for 75 s"
  local out
  echo "  -- valkeyduet's settings: repl-timeout 10, backlog 64mb"
  fresh || return
  fill a 1000 base:; same_offset 10
  linkcut; sleep 12; out=$(Va status); echo "$out" | sed 's/^/  | /'; linkheal; wait_healthy
  cut_run 15 100 100 && { [ "$CUT_KIND" = "partial resync" ] && ok "15 s cut: partial resync" || bad "15 s cut: $CUT_KIND"; }
  wait_healthy
  cut_run 75 100 100 && { [ "$CUT_KIND" = "partial resync" ] && ok "75 s cut: partial resync" || bad "75 s cut: $CUT_KIND"; }
  check "verify says IDENTICAL" Va verify --wait 30
  echo "  -- Valkey's own repl-timeout (60 s)"
  fresh --repl-timeout 60 || return
  fill a 1000 base:; same_offset 10
  cut_run 15 100 100
  wait_healthy
  cut_run 75 100 100
  check "verify says IDENTICAL" Va verify --wait 30
  echo "  -- a backlog of 1mb, and 3 MB written during the cut"
  fresh --backlog-size 1mb || return
  fill a 1000 base:; same_offset 10
  cut_run 15 300 10000 && { [ "$CUT_KIND" = "full resync" ] && ok "more written during the cut than the backlog holds: full resync" || bad "small backlog: $CUT_KIND"; }
  check "verify says IDENTICAL" Va verify --wait 30
}

# refuse_run LABEL COMMAND...: write 200 times a second, run COMMAND, report when the first write is refused
refuse_run() {
  local label=$1 t0 t1 d; shift
  $P load --node a --rate 200 --seconds 60 --stop-on-error --prefix r: --out "$WORK/t06.ack" > "$WORK/t06.json" &
  sleep 2; t0=$(ms); "$@" >/dev/null; t1=$(ms); wait
  d=$(J t06 first_error_at_ms)
  if [ -n "$d" ]; then
    d=$(python3 -c "print(int($(J t06 started_at_ms) + $d - $t0))")
    ok "$label (the command took $((t1 - t0)) ms): first write refused $d ms after the command began. Error: $(J t06 first_error)"
  else bad "$label: no write was refused in 60 s"; fi
}

t06() { echo "== t06 --require-replica: the primary refuses writes when no replica is following"
  local n out
  fresh --require-replica || return
  [ "$(q a set t06 1)" = OK ] && ok "with the replica attached the primary accepts writes" || bad "write with replica"
  Va status | grep "writes without" | sed 's/^/  | /'
  refuse_run "replica stopped with docker/podman stop" $CT stop -t 20 ${RIG}-b
  Va status | grep "writes without" | sed 's/^/  | /'
  $CT start ${RIG}-b >/dev/null; n=$($P until a 60 OK set t06 2) && echo "  writes accepted again $n ms after the replica's container was started"
  wait_healthy
  refuse_run "replica killed with SIGKILL" $CT kill -s KILL ${RIG}-b
  $CT start ${RIG}-b >/dev/null; n=$($P until a 60 OK set t06 3) && echo "  writes accepted again $n ms after the replica's container was started"
  wait_healthy
  refuse_run "link cut, replica alive but out of reach" linkcut
  linkheal; n=$($P until a 60 OK set t06 4) && echo "  writes accepted again $n ms after the link returned"
  wait_healthy
  $CT kill -s KILL ${RIG}-a >/dev/null; sleep 1
  promote_disconnected || return
  out=$(q b set solo 1); case "$out" in NOREPLICAS*) ok "a promoted node that requires a replica refuses writes while it is alone";; *) bad "promoted node alone: $out";; esac
  recover_b --solo 2>&1 | sed 's/^/  | /'
  [ "$(q b set solo 1)" = OK ] && ok "promote --solo lifts the requirement until the next restart" || bad "promote --solo"
  echo "  -- the default, for comparison"
  fresh || return
  $P load --node a --rate 200 --seconds 22 --prefix r: --out "$WORK/t06d.ack" > "$WORK/t06d.json" &
  sleep 2; linkcut; wait
  [ "$(J t06d errors)" = 0 ] && ok "without --require-replica: $(J t06d acked) writes accepted in 22 s, the last 20 s with the link cut; none refused" || bad "default mode refused writes: $(J t06d first_error)"
  echo "  keys on A $(q a dbsize), on B $(q b dbsize) while cut: what A accepted alone exists on A only until the link returns"
  linkheal
  check "verify says IDENTICAL after the link returned" Va verify --wait 60
}

t07() { echo "== t07 persistence and guarded restarts"
  local out rc f p
  echo "  -- --persistence none"
  fresh --persistence none || return
  [ "$($CT inspect -f '{{.HostConfig.RestartPolicy.Name}}' ${RIG}-a)" = no ] && ok "valkeyduet creates the container without automatic restart" || bad "restart policy"
  fill a 1000 base:; same_offset 10
  [ "$(q b dbsize)" = 1000 ] || bad "replica not filled"
  $CT restart -t 20 ${RIG}-a >/dev/null
  if refused_start && [ "$(q b dbsize)" = 1000 ]; then
    ok "volatile primary stayed down and its replica retained all 1000 keys"
  else
    bad "volatile restart allowed or replica data lost"
  fi

  echo "  -- the default (--persistence aof)"
  fresh || return
  [ "$($CT inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$RIG-a")" = no ] \
    && ok "a persistent primary cannot auto-restart after recovery" || bad "persistent restart policy"
  fill a 1000 base:; same_offset 10; sleep 2
  $CT kill -s KILL ${RIG}-a >/dev/null; $CT start ${RIG}-a >/dev/null; $P until a 30 PONG ping >/dev/null; wait_healthy
  [ "$(q a dbsize)" = 1000 ] && [ "$(q b dbsize)" = 1000 ] && ok "primary killed and started again 2 s after the last write: both nodes have all 1000 keys ($(resync_kind a 0 0) of the replica)" || bad "aof: A=$(q a dbsize) B=$(q b dbsize)"
  $CT restart -t 20 ${RIG}-a >/dev/null; $P until a 30 PONG ping >/dev/null; wait_healthy
  [ "$(q a dbsize)" = 1000 ] && [ "$(q b dbsize)" = 1000 ] && ok "primary restarted cleanly: both nodes have all 1000 keys ($(resync_kind a 0 0) of the replica)" || bad "aof clean restart"

  echo "  -- --persistence rdb (snapshots only)"
  fresh --persistence rdb || return
  fill a 1000 base:; q a bgsave >/dev/null; sleep 1; fill a 500 late:; same_offset 10
  echo "  1000 keys, snapshot, 500 more keys: A has $(q a dbsize), B has $(q b dbsize)"
  $CT kill -s KILL ${RIG}-a >/dev/null; $CT start ${RIG}-a >/dev/null
  if refused_start && [ "$(q b dbsize)" = 1500 ]; then
    ok "stale snapshot rejected and all 1500 keys retained on the replica"
  else
    bad "an older snapshot was allowed to replace a newer copy"
  fi
  fresh --persistence rdb || return
  fill a 1500 base:; same_offset 10
  $CT restart -t 20 ${RIG}-a >/dev/null; $P until a 30 PONG ping >/dev/null; wait_healthy
  [ "$(q a dbsize)" = 1500 ] && [ "$(q b dbsize)" = 1500 ] && ok "primary restarted cleanly (it saves on shutdown): both nodes have all 1500 keys ($(resync_kind a 0 0))" || bad "rdb clean restart: A=$(q a dbsize) B=$(q b dbsize)"

  echo "  -- the primary's data directory is wiped (disk replaced, wrong volume mounted)"
  fresh || return
  fill a 1000 base:; same_offset 10
  $CT stop -t 20 ${RIG}-a >/dev/null
  $CT run --rm --name ${RIG}-wipe --entrypoint sh -v ${RIG}-a-data:/data "$IMG" -c 'rm -rf /data/* /data/.[!.]* 2>/dev/null; true'
  $CT start ${RIG}-a >/dev/null 2>&1; sleep 5
  out=$($CT logs ${RIG}-a 2>&1 | grep -c "not starting")
  [ "$out" -ge 1 ] && [ "$(q b dbsize)" = 1000 ] && ok "the node refuses to start on a data directory without its role file (container state: $($CT inspect -f '{{.State.Status}}' ${RIG}-a)); the replica keeps its 1000 keys" || bad "wiped primary: log matches $out, B has $(q b dbsize) keys"
  $CT logs ${RIG}-a 2>&1 | grep valkeyduet | sed -n '1,3s/^/  | /p'
  promote_disconnected || return
  Va down >/dev/null || { bad "recovery stopped because down did not confirm removal"; return 1; }
  node_up a replica > "$WORK/up-a.out" 2>&1; rc=$?
  [ $rc = 0 ] && [ "$(role a)" = slave ] && [ "$(q a dbsize)" = 1000 ] && ok "way out: promote the replica, then \`up --role replica\` on the wiped node; it copied the 1000 keys back" || bad "recovery: $(cat "$WORK/up-a.out")"
}

t08() { echo "== t08 the replica is stopped while the primary keeps writing"
  local mode n f p t0 t
  for mode in aof rdb; do
    fresh --persistence $mode || return
    fill a 10000 base:; same_offset 10
    f=$(inf a sync_full); p=$(inf a sync_partial_ok)
    t0=$(ms); $CT stop -t 20 ${RIG}-b >/dev/null; t=$(( $(ms) - t0 ))
    fill a 20000 more:
    [ "$(q a set alone 1)" = OK ] && ok "--persistence $mode: the primary served writes alone (20000 keys)" || bad "primary alone"
    Va status >/dev/null 2>&1; [ $? = 1 ] && ok "status says DEGRADED" || bad "status with the replica down"
    $CT start ${RIG}-b >/dev/null
    n=$($P until b 120 30001 dbsize) && ok "replica has all 30001 keys $n ms after its container was started ($(resync_kind a "$f" "$p")); stopping it had taken $t ms" || bad "replica did not catch up"
    wait_healthy; check "verify says IDENTICAL" Va verify --wait 30
  done
}

t09() { echo "== t09 verify finds differences made on purpose"
  local out rc
  fresh || return
  q a set s1 one >/dev/null; q a set s2 two >/dev/null; q a set s3 three >/dev/null; q a set s4 four >/dev/null
  q a set "with space" v >/dev/null; q a set ttl1 v ex 3600 >/dev/null
  q a hset h1 f1 v1 f2 v2 >/dev/null; q a rpush l1 a b c >/dev/null; q a sadd st1 x y z >/dev/null
  q a zadd z1 1 a 2 b >/dev/null; q a xadd x1 1-1 f v >/dev/null; q a -n 1 set other-db v >/dev/null
  printf 'SET "bin\\x00\\xffkey" v\n' | q a >/dev/null
  same_offset 10
  out=$(Va verify); rc=$?
  [ $rc = 0 ] && ok "strings, a hash, a list, a set, a sorted set, a stream, a key with an expiry, a key with bytes 00 and ff in its name, a key in database 1: $out" || bad "verify before: $out"
  q b config set replica-read-only no >/dev/null
  q b set s1 changed >/dev/null; q b del s2 >/dev/null; q b set extra 1 >/dev/null; q b hset h1 f2 other >/dev/null
  q b expire ttl1 60 >/dev/null; q b del s4 >/dev/null; q b rpush s4 now-a-list >/dev/null; q b -n 1 set other-db changed >/dev/null
  q b srem st1 z >/dev/null
  out=$(Va verify); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 1 ] && echo "$out" | grep -q "6 differ, 1 only here, 1 only on the peer" && ok "verify on A finds all 8: changed string, hash field, set member, expiry, type, the key in database 1, the deleted key, the extra key" || bad "verify did not find exactly the 8 differences (rc=$rc)"
  out=$(Vb verify --ignore-ttl); rc=$?
  [ $rc = 1 ] && echo "$out" | grep -q "5 differ, 1 only here, 1 only on the peer" && ok "verify on B with --ignore-ttl: the expiry difference is left out, here and peer are swapped" || bad "verify --ignore-ttl: $(echo "$out" | tail -1)"
  out=$(Va verify --json | jf identical); [ "$out" = False ] && ok "verify --json says identical: false" || bad "json: $out"
  $CT rm -f ${RIG}-b >/dev/null; $CT volume rm ${RIG}-b-data >/dev/null; node_up b replica >/dev/null 2>&1
  check "after the replica was rebuilt from an empty data directory, verify says IDENTICAL" Va verify --wait 30
}

t10() { echo "== t10 passwords stay out of sight"
  local pid n hits out i
  fresh || return
  cat "$WORK/secret" "$WORK/conf-a/admin.pw" "$WORK/conf-b/admin.pw" > "$WORK/needles"; chmod 600 "$WORK/needles"
  ( for i in 1 2 3; do Va status; Va verify; Va switch; Vb status; Va switch; done >/dev/null 2>&1 ) & pid=$!
  n=0; hits=0
  while kill -0 $pid 2>/dev/null; do
    n=$((n + 1))
    ps axww -o command | grep -F -f "$WORK/needles" >/dev/null && hits=$((hits + 1))
    $CT top ${RIG}-a 2>/dev/null | grep -F -f "$WORK/needles" >/dev/null && hits=$((hits + 1))
    $CT top ${RIG}-b 2>/dev/null | grep -F -f "$WORK/needles" >/dev/null && hits=$((hits + 1))
  done
  [ $hits = 0 ] && [ $n -gt 5 ] && ok "no password in $n samples of the host's process list and of both containers' while status, verify and switch ran" || bad "password seen in a process list ($hits hits in $n samples)"
  out=$($CT inspect ${RIG}-a ${RIG}-b | grep -c -F -f "$WORK/needles"); [ "$out" = 0 ] && ok "none in the container definitions (inspect)" || bad "password in inspect"
  out=$( { $CT logs ${RIG}-a; $CT logs ${RIG}-b; node_up a primary --dry-run; } 2>&1 | grep -c -F -f "$WORK/needles"); [ "$out" = 0 ] && ok "none in the container logs or in \`up --dry-run\`" || bad "password in logs or dry run"
  out=$(python3 -c 'import os, sys
d = sys.argv[1]
print(oct(os.stat(d).st_mode & 0o777), " ".join(sorted(set(oct(os.stat(os.path.join(d, f)).st_mode & 0o777) for f in os.listdir(d)))))' "$WORK/conf-a")
  [ "$out" = "0o700 0o600" ] && ok "config directory is 0700 and every file in it 0600" || bad "config modes: $out"
  out=$($CT exec ${RIG}-a valkey-cli ping 2>&1); case "$out" in *NOAUTH*) ok "without a password Valkey answers: $out";; *) bad "unauthenticated: $out";; esac
  out=$(printf 'SET x 1\nCONFIG GET primaryauth\nCONFIG SET maxmemory 0\nFLUSHALL\nREPLICAOF NO ONE\nACL LIST\nSHUTDOWN NOSAVE\nEVAL "return redis.call([[DEL]], [[x]])" 0\n' | $CT exec -i ${RIG}-a sh /etc/valkeyduet/cli.sh peer 2>&1 | grep -c NOPERM)
  [ "$out" = 8 ] && ok "the peer account is refused SET, CONFIG GET, CONFIG SET, FLUSHALL, REPLICAOF, ACL LIST, SHUTDOWN and a script that writes" || bad "peer account: $out of 8 refused"
  out=$(printf 'GET x\nDBSIZE\n' | $CT exec -i ${RIG}-a sh /etc/valkeyduet/cli.sh peer 2>&1 | grep -c NOPERM)
  [ "$out" = 0 ] && ok "the peer account may read" || bad "peer account cannot read"
}

t11() { echo "== t11 Quadlet unit"
  local d=$WORK/quadlet out
  fresh || return
  # node_opts prints a list of options, which has to be split into words.
  # shellcheck disable=SC2046
  out=$($V quadlet --role replica $(node_opts b) --dry-run)
  echo "$out" | grep -q "^Exec=sh /etc/valkeyduet/start.sh" && echo "$out" | grep -q "^Restart=no" && ! echo "$out" | grep -q "^WantedBy=" && echo "$out" | grep -q "^Volume=${RIG}-b-data:/data" \
    && ok "quadlet --dry-run prints a unit with the same command and volumes as \`up\`" || bad "quadlet --dry-run"
  if [ "$CT" != podman ] || ! systemctl --user show-environment >/dev/null 2>&1; then
    skip_scenario "running the unit needs Podman and a systemd user session (this host: $CT, $(uname -s))"; return 0
  fi
  $CT rm -f ${RIG}-b >/dev/null
  # the same list of options, split into words
  # shellcheck disable=SC2046
  $V quadlet --role replica $(node_opts b) --out "$d" >/dev/null || { bad "unit generation"; return 1; }
  python3 test/sandbox.py link "$WORK" "$$" "$RIG-b" || { bad "link private test unit"; return 1; }
  if systemctl --user start "${RIG}-b.service"; then
    ok "systemd started the generated unit"
  else
    bad "unit did not start: $(systemctl --user status "${RIG}-b.service" 2>&1 | tail -3)"
    return 1
  fi
  wait_healthy && ok "the systemd-managed node follows the primary" || bad "not healthy under systemd"
  q a set via-quadlet 1 >/dev/null; $P until b 30 1 get via-quadlet >/dev/null && ok "a write on A reaches the systemd-managed node" || bad "A -> B with Quadlet"
  check "switch works with the systemd-managed node" Va switch
  check "verify says IDENTICAL" Va verify --wait 30
  python3 test/sandbox.py detach "$WORK" "$$" || { bad "detach private test unit"; return 1; }
}

t12() { echo "== t12 bundle and load: the image as a file for a host that cannot pull"
  local f=$WORK/image.tar out rc id
  rm -f "$f" "$f.sha256" "$f.cut" "$f.cut.sha256"
  id=$($CT image inspect --format '{{.Id}}' "$IMG"); id=${id#sha256:}
  out=$($V bundle --out "$f"); rc=$?; echo "$out" | sed "s#$WORK#.work#g; s/^/  | /"
  [ $rc = 0 ] && [ -s "$f" ] && [ "$(cut -d' ' -f1 "$f.sha256")" = "$(python3 -c 'import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as f:
    for b in iter(lambda: f.read(1 << 20), b""):
        h.update(b)
print(h.hexdigest())' "$f")" ] && ok "bundle wrote the image file ($(wc -c < "$f" | tr -d ' ') bytes) and a checksum file that matches it" || bad "bundle (rc=$rc)"
  $V bundle --out "$f" >/dev/null 2>&1; [ $? = 1 ] && ok "bundle does not overwrite an existing file without --force" || bad "bundle overwrote a file"
  out=$($V load "$f"); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 0 ] && echo "$out" | grep -q "^checksum   ok" && echo "$out" | grep -q "^image id   sha256:$id\$" && ok "load checked the file and loaded it; the image id is the one that was saved" || bad "load (rc=$rc)"
  # a file cut short on the way, with the checksum of the whole one
  python3 -c 'import sys
d = open(sys.argv[1], "rb").read()
open(sys.argv[2], "wb").write(d[:len(d) // 2])' "$f" "$f.cut"; sed 's/image.tar$/image.tar.cut/' "$f.sha256" > "$f.cut.sha256"
  out=$($V load "$f.cut" 2>&1); rc=$?; echo "$out" | head -1 | sed "s#$WORK#.work#g; s/^/  | /"
  [ $rc = 1 ] && echo "$out" | grep -q "Nothing was loaded" && ok "load refuses a file that does not match its checksum" || bad "load of a cut file (rc=$rc)"
  rm -f "$f.cut.sha256"; $V load "$f.cut" >/dev/null 2>&1; [ $? = 1 ] && ok "load refuses a file that has no checksum file next to it" || bad "load without a checksum file"
  rm -f "$f" "$f.sha256" "$f.cut"
}

t14() { echo "== t14 verify includes hash expiry and stream recovery state"
  local out rc
  rig_up || { bad "verification rig"; return; }
  Va verify --summary --min-keys 1 >/dev/null 2>&1; rc=$?
  [ "$rc" = 2 ] && ok "two empty copies cannot satisfy a minimum of one key" || bad "minimum keys rc=$rc"
  q a eval "for i=1,260 do redis.call('hset',KEYS[1],tostring(i),'value') end return 1" 1 clients >/dev/null
  q a eval "for i=1,24 do redis.call('xadd',KEYS[1],i..'-0','order',i) end return 1" 1 invoices >/dev/null
  q a xgroup create invoices billed 0 >/dev/null
  q a xreadgroup group billed report count 24 streams invoices '>' >/dev/null
  same_offset 20 && [ "$(q b xpending invoices billed | sed -n '1p')" = 24 ] &&
    [ "$(q b hlen clients)" = 260 ] || { bad "seed the pending list and hash"; return; }
  check "matching streams, consumers, pending lists and 260 hash fields" Va verify --min-keys 2
  # Deliberately diverge only this disposable replica. Never do this in service.
  q b config set replica-read-only no >/dev/null
  [ "$(q b hpexpire clients 1800000 fields 1 258)" = 1 ] || { bad "expire one field"; return; }
  out=$(Va verify --json --summary); rc=$?
  if [ "$rc" = 1 ] && echo "$out" | python3 -c '
import json, sys
s = sys.stdin.read()
r = json.loads(s)
sys.exit(not (r["identical"] is False and r["counts"]["differ"] == 1
              and "clients" not in s and "invoices" not in s))'; then
    ok "a single field expiry differs, summary contains counts without key names"
  else bad "field expiry: $out rc=$rc"; fi
  check "ignore-ttl explicitly excludes field expiry" Va verify --ignore-ttl
  [ "$(q b hpersist clients fields 1 258)" = 1 ] || { bad "remove field expiry"; return; }
  [ "$(q b xack invoices billed 24-0)" = 1 ] || { bad "acknowledge only the last entry"; return; }
  out=$(Va verify --json --ignore-ttl); rc=$?
  if [ "$rc" = 1 ] && echo "$out" | python3 -c '
import json, sys
sys.exit(json.load(sys.stdin)["differ"] != ["invoices"])'; then
    ok "pending entry 24 is checked even with identical stream contents"
  else bad "XACK: $out rc=$rc"; fi
  q a xack invoices billed 24-0 >/dev/null
  check "same acknowledgement on the primary restores equality" Va verify --wait 10
  q b xgroup createconsumer invoices billed another >/dev/null
  Va verify >/dev/null; rc=$?
  [ "$rc" = 1 ] && ok "a consumer with no pending entries still matters" || bad "consumer rc=$rc"
  q b xgroup delconsumer invoices billed another >/dev/null
  q b xgroup create invoices another 0 >/dev/null
  Va verify >/dev/null; rc=$?
  [ "$rc" = 1 ] && ok "an additional consumer group differs" || bad "group rc=$rc"
  q b xgroup destroy invoices another >/dev/null
  check "clean group state" Va verify
  q b xsetid invoices 25-0 >/dev/null
  Va verify >/dev/null; rc=$?
  [ "$rc" = 1 ] && ok "different stream cursors are detected" || bad "last ID rc=$rc"
}

t13() { echo "== t13 conflicting configuration and a damaged AOF tail"
  local rc before after
  fresh || return
  cp "$WORK/conf-a/duet.env" "$WORK/original.env" || { bad "save environment"; return; }
  node_up a primary --peer unintended.invalid >"$WORK/duplicate.out" 2>&1; rc=$?
  [ "$rc" = 1 ] && cmp -s "$WORK/conf-a/duet.env" "$WORK/original.env" && wait_healthy &&
    ok "duplicate up leaves the live peer address unchanged" || { bad "unexpected reconfiguration"; return; }
  [ "$(q a set before-stop retained)" = OK ] && Va verify --wait 15 >/dev/null &&
    [ "$(q b get before-stop)" = retained ] || { bad "replicate test value"; return; }
  Va down >/dev/null || { bad "stop primary"; return; }
  # Damage only this run's disposable primary after it is stopped.
  before=$($CT run --rm --network none --entrypoint sh -v "${RIG}-a-data:/data" "$IMG" -ec '
    cd /data/appendonlydir
    set -- *.incr.aof
    test "$#" = 1 && test -s "$1" || exit 2
    printf BAD >> "$1"
    sha256sum "$1"') || { bad "prepare incomplete append"; return; }
  node_up a primary >"$WORK/damaged.out" 2>&1; rc=$?
  [ "$rc" = 1 ] && $CT logs "$RIG-a" 2>&1 | grep -q 'AOF verification failed' &&
    ok "the primary refuses to serve a damaged log" || { bad "damaged log accepted or wrong error"; return; }
  after=$($CT run --rm --network none --entrypoint sh -v "${RIG}-a-data:/data:ro" "$IMG" -ec '
    cd /data/appendonlydir
    sha256sum ./*.incr.aof | sed "s#  \./#  #"') || { bad "read preserved segment"; return; }
  [ "$before" = "$after" ] && [ "$(q b get before-stop)" = retained ] &&
    ok "the original log and replica value are intact" || bad "data changed on startup failure"
}

# deny_disk NODE / allow_disk NODE: Valkey on NODE can no longer write its snapshot / can again
deny_disk() { $CT exec -u 0 "$RIG-$1" sh -c 'chown root /data && chmod 555 /data'; }
allow_disk() { $CT exec -u 0 "$RIG-$1" sh -c 'chown valkey /data && chmod 755 /data'; }

# lose_probe NODE: kill the next valkey-cli with which serve asks NODE about itself
lose_probe() {
  $CT exec -i "$RIG-$1" timeout 30 bash -s <<'SH'
while :; do
  for p in /proc/[0-9]*; do
    { IFS= read -r -d '' a && IFS= read -r -d '' b && IFS= read -r -d '' c && IFS= read -r -d '' d && IFS= read -r -d '' e; } 2>/dev/null < "$p/cmdline" || continue
    [ "$a $e" = "valkey-cli 127.0.0.1" ] && kill -9 "${p#/proc/}" 2>/dev/null && exit 0
  done 2>/dev/null
done
SH
}

t15() { echo "== t15 serve: the HTTP role checks through a lost probe, a switch, refused writes, a stop and a promote"
  local pa pb t out n pid rc lost=
  fresh || return
  # With the default interval. A balancer that asks every 2 s must not see one lost probe twice in a row.
  pa=$(free_port); $V serve --name "$RIG-a" --listen "127.0.0.1:$pa" > "$WORK/serve-a.log" 2>&1 & SERVERS="$!"
  t=$(http_until 15 $pa/primary=200) || bad "serve with its defaults: $t"
  for _ in 1 2 3; do
    http_gap 4 $pa/primary > "$WORK/gap" & pid=$!
    lose_probe a || bad "no probe was killed"; wait $pid; lost="$lost $(tr ' ' : < "$WORK/gap")"
  done
  n=$(tr ' ' '\n' <<< "$lost" | awk -F: 'NF == 2 && $1 <= 1 && $2 < 1000 {n++} END {print n + 0}')
  [ "$n" = 3 ] && ok "one lost probe of the primary, 3 times: /primary was not 200 for less than 1 s each time (gaps:ms$lost)" || bad "one lost probe (gaps:ms):$lost"
  serve_stop
  pa=$(free_port); pb=$(free_port)
  $V serve --name "$RIG-a" --listen "127.0.0.1:$pa" --interval 0.5 --stale-after 3 --max-lag-bytes 1048576 > "$WORK/serve-a.log" 2>&1 & SERVERS="$!"
  $V serve --name "$RIG-b" --listen "127.0.0.1:$pb" --interval 0.5 --stale-after 3 --max-lag-bytes 1048576 > "$WORK/serve-b.log" 2>&1 & SERVERS="$SERVERS $!"
  t=$(http_until 15 $pa/primary=200 $pb/primary=503 $pa/replica=503 $pb/replica=200 $pa/health=200 $pb/health=200) &&
    ok "A answers as the primary and B as the replica, $t ms after the start of serve" || { bad "first answers: $t"; cat "$WORK"/serve-?.log; serve_stop; return; }
  out=$(http_body $pa state); echo "  | $out"
  echo "$out" | jf primary.ready | grep -q True && ! echo "$out" | grep -qF -e "$(inf a run_id)" -e "$(inf a master_replid)" -e "$IP_B" -e "$(cat "$WORK/secret")" &&
    ok "/state holds no run ID, replication ID, address or secret" || bad "/state: $out"
  n=$(q a dbsize); [ "$n" = 0 ] && [ "$(inf a rdb_changes_since_last_save)" = 0 ] && ok "serve wrote nothing" || bad "serve changed the data ($n keys)"
  Va switch >/dev/null || bad "switch"
  t=$(http_until 15 $pa/primary=503 $pb/primary=200 $pa/replica=200 $pb/replica=503) && ok "switch: the answers followed the roles within $t ms after the command returned" || bad "after switch: $t"
  deny_disk b; q b bgsave >/dev/null
  t=$(http_until 15 $pb/primary=503 $pa/primary=503) && ok "the primary refuses writes (failed snapshot): /primary is 503 after $t ms" || bad "refused writes: $t"
  allow_disk b; q b bgsave >/dev/null
  t=$(http_until 15 $pb/primary=200) && ok "a successful snapshot opens it again after $t ms" || bad "recovered writes: $t"
  $CT pause "$RIG-b" >/dev/null
  t=$(http_until 15 $pb/primary=503) && ok "a primary that hangs: /primary is 503 after $t ms" || bad "hung primary: $t"
  sleep 20
  n=$($CT top "$RIG-a" 2>/dev/null | grep -c 'valkey-cli')
  [ "$n" -le 6 ] && ok "20 s with a peer that hangs left $n valkey-cli processes on the other node" || bad "$n valkey-cli processes piled up"
  $CT unpause "$RIG-b" >/dev/null
  t=$(http_until 20 $pb/primary=200 $pa/replica=200) && ok "it is back $t ms after it continued" || bad "continued primary: $t"
  $CT stop -t 20 "$RIG-b" >/dev/null
  t=$(http_until 15 $pb/primary=503 $pb/replica=503 $pa/primary=503 $pa/replica=503) && ok "the primary is stopped: no node is offered for writes ($t ms after the stop returned)" || bad "stopped primary: $t"
  for _ in $(seq 30); do [ "$(inf a master_link_status)" = down ] && break; sleep 1; done
  out=$(Va promote --plan 2>&1) && n=$(echo "$out" | sed -n 's/^Confirmation code: //p') &&
    Va promote --confirm "$n" --peer-fenced TEST-15 --accept-data-loss >/dev/null || bad "promote: $out"
  t=$(http_until 15 $pa/primary=200 $pb/primary=503) && ok "manual promote: A is offered for writes $t ms after the command returned" || bad "after promote: $t"
  sed 's/^/  | A: /' "$WORK/serve-a.log"
  for pid in $SERVERS; do
    kill -TERM "$pid"; wait "$pid"; rc=$?
    [ $rc = 0 ] && ok "serve ends with status 0 on SIGTERM" || bad "SIGTERM: status $rc"
  done
  SERVERS=
}

t16() { echo "== t16 a primary that refuses writes is not healthy"
  local out rc side
  fresh || return
  deny_disk a; q a bgsave >/dev/null; sleep 1
  out=$(q a set k v); case "$out" in *MISCONF*) ok "after a failed snapshot Valkey refuses SET: $(echo "$out" | cut -c1-70)...";; *) bad "expected MISCONF: $out";; esac
  for side in a b; do
    out=$($V check --name "$RIG-$side" --json); rc=$?
    [ $rc = 1 ] && echo "$out" | grep -q persistence_error && ok "check on $side reports persistence_error" || bad "check on $side: $out (rc=$rc)"
    out=$($V status --name "$RIG-$side"); rc=$?; echo "$out" | sed "s/^/  | $side: /"
    [ $rc = 1 ] && echo "$out" | grep -q "saving to disk.*FAILED" && ok "status on $side is DEGRADED and names the failed snapshot" || bad "status on $side (rc=$rc)"
  done
  Va check --json | grep -q writes_blocked && ok "check on the primary also reports writes_blocked" || bad "check on the primary"
  allow_disk a; q a bgsave >/dev/null; sleep 1
  check "HEALTHY again after a successful snapshot" Va status
  q a config set maxmemory 1 >/dev/null
  out=$(Va status); rc=$?
  [ $rc = 1 ] && echo "$out" | grep -q "REFUSED (OOM" && Vb check --json | grep -q memory_limit && ok "maxmemory reached: status on A says REFUSED (OOM), check on B says memory_limit" || bad "maxmemory (rc=$rc): $out"
  q a config set maxmemory 0 >/dev/null
  check "HEALTHY again without the limit" Va check
}

t17() { echo "== t17 rejoin of an old primary that an application still writes to"
  local out rc last kept f
  fresh || return
  fill a 200000 base:; same_offset 30
  # The mistake under test: the operator reported A as fenced, and it was only cut off.
  linkcut
  for _ in $(seq 30); do [ "$(inf b master_link_status)" = down ] && break; sleep 1; done
  out=$(Vb promote --plan | sed -n 's/^Confirmation code: //p')
  Vb promote --confirm "$out" --peer-fenced TEST-17 --accept-data-loss >/dev/null && linkheal || { bad "two primaries"; return; }
  # The client stops at the first error, so the last number is the last write it was told is done.
  # shellcheck disable=SC2016
  $CT exec -d "$RIG-a" sh -c 'sh /etc/valkeyduet/cli.sh local -r 100000000 incr orders 2>&1 | awk "{ print } !/^[0-9]+\$/ { exit }" > /tmp/acked'
  sleep 1
  out=$(Va rejoin --yes); rc=$?; echo "$out" | sed 's/^/  | /'
  [ $rc = 0 ] && echo "$out" | grep -q "An application may still reach it" && ok "rejoin names the node that is still written to" || bad "rejoin (rc=$rc)"
  sleep 1
  last=$($CT exec "$RIG-a" sh -c 'grep "^[0-9]" /tmp/acked | tail -1'); out=$($CT exec "$RIG-a" tail -1 /tmp/acked)
  f=$($CT exec "$RIG-a" sh -c 'ls /data/valkeyduet-backup' | head -1)
  kept=$($CT run --rm --network none --name "$RIG-look" --entrypoint sh -v "$RIG-a-data:/d:ro" "$IMG" -c "cp /d/valkeyduet-backup/$f /tmp/dump.rdb && cd /tmp && valkey-server --port 7000 --dir /tmp --save '' --daemonize yes --logfile /tmp/log >/dev/null && sleep 1 && valkey-cli -p 7000 get orders" 2>&1)
  echo "  last acknowledged INCR: $last, orders in the snapshot: $kept, on the new primary: $(q b exists orders). The client then got: $(echo "$out" | cut -c1-60)"
  [ -n "$last" ] && [ "$last" = "$kept" ] && ok "every acknowledged write is in the snapshot" || bad "$last acknowledged, $kept in the snapshot"
  [ "$(q a config get min-replicas-to-write | tail -1)" = 0 ] && [ "$(inf a paused_reason)" = none ] && ok "the hold on writes is released" || bad "still paused: $(inf a paused_reason)"
  check "verify says IDENTICAL" Va verify --wait 30
}

t18() { echo "== t18 the only remaining primary restarts while the other server is gone"
  local out rc mode
  local fence="--peer-fenced TEST-18 --accept-data-loss"
  for mode in aof rdb; do
    echo "  -- the replica's server is lost (--persistence $mode)"
    fresh --persistence $mode || return
    fill a 1000 base:; same_offset 10
    $CT rm -f "$RIG-b" >/dev/null; $CT volume rm "$RIG-b-data" >/dev/null
    $CT stop -t 20 "$RIG-a" >/dev/null; $CT start "$RIG-a" >/dev/null
    refused_start && ok "the primary does not start by itself without its peer" || bad "unattended start"
    Va down >/dev/null
    out=$(node_up a primary --alone 2>&1); rc=$?
    [ $rc = 1 ] && echo "$out" | grep -q -- '--peer-fenced RECORD' && ok "up --alone asks for the isolation record" || bad "up --alone without a record (rc=$rc): $out"
    # shellcheck disable=SC2086
    out=$(node_up a primary --alone $fence 2>&1); rc=$?; echo "$out" | sed 's/^/  | /'
    [ $rc = 0 ] && [ "$(q a dbsize)" = 1000 ] && [ "$(q a set after 1)" = OK ] && ok "up --alone serves all 1000 keys and accepts a write" || bad "up --alone (rc=$rc): $($CT logs --tail 3 "$RIG-a" 2>&1)"
    $CT stop -t 20 "$RIG-a" >/dev/null; $CT start "$RIG-a" >/dev/null
    refused_start && ok "the permission was for one start" || bad "a second start without a decision"
  done
  Va down >/dev/null
  # shellcheck disable=SC2086
  node_up a primary --alone $fence >/dev/null 2>&1 && node_up b replica >/dev/null 2>&1 && wait_healthy && [ "$(q b dbsize)" = 1001 ] \
    && ok "a new empty replica copies all 1001 keys" || bad "new replica"
  # shellcheck disable=SC2015
  $CT restart -t 20 "$RIG-a" >/dev/null; $P until a 30 PONG ping >/dev/null && wait_healthy && ok "with a replica the same container restarts as usual" || bad "restart with a replica"

  echo "  -- the promoted node restarts before the old primary is back"
  fresh || return
  fill a 1000 base:; same_offset 10
  $CT kill -s KILL "$RIG-a" >/dev/null; sleep 1
  promote_disconnected || return
  fill b 30 new:
  Vb down >/dev/null
  # shellcheck disable=SC2086
  out=$(node_up b primary --alone $fence 2>&1); rc=$?
  [ $rc = 0 ] && [ "$(q b dbsize)" = 1030 ] && ok "the promoted node restarts alone with its 1030 keys" || bad "promoted node (rc=$rc): $out"
  Va down >/dev/null
  # shellcheck disable=SC2086
  out=$(node_up a primary --alone $fence 2>&1); rc=$?
  [ $rc = 1 ] && $CT logs "$RIG-a" 2>&1 | grep -q "The peer answered" && ok "the old primary cannot use --alone while the new one answers" || bad "two primaries (rc=$rc): $out"
  open_returning_primary || return
  Va rejoin --yes --no-diff >/dev/null; rc=$?
  [ $rc = 0 ] && check "verify says IDENTICAL after the rejoin" Va verify --wait 30 || bad "rejoin (rc=$rc)"
}

# lose NODE...: remove a node with its volume and its configuration
lose() { local n; for n in "$@"; do $CT rm -f "$RIG-$n" >/dev/null; $CT volume rm "$RIG-$n-data" >/dev/null; rm -rf "$WORK/conf-$n"; done; }
# save_rdb NODE FILE: a new snapshot, copied out of the container the way an operator would
save_rdb() {
  local before
  before=$(inf "$1" rdb_saves); q "$1" bgsave >/dev/null
  for _ in $(seq 50); do [ "$(inf "$1" rdb_saves)" -gt "$before" ] && break; sleep 0.2; done
  $CT exec "$RIG-$1" cat /data/dump.rdb > "$2"
}
# on_volume COMMAND: a shell command with A's data volume at /data. No network, no Valkey.
on_volume() { $CT run --rm --network none --name "$RIG-look" --entrypoint sh -v "$RIG-a-data:/data" "$IMG" -c "$1"; }
data_files() { on_volume 'ls -A /data' | tr '\n' ' '; }
# restore_refused TEXT PATTERN FILE [options]: --restore has to fail with this message and leave the volume empty
# `podman inspect NAME` also finds a volume whose name only starts with NAME, so ask for a container.
restore_refused() {
  local text=$1 pattern=$2 file=$3 out rc
  shift 3
  out=$(node_up a primary --restore "$file" "$@" 2>&1); rc=$?
  if [ $rc = 1 ] && echo "$out" | grep -q -- "$pattern" && [ -z "$(data_files)" ] && ! $CT container inspect "$RIG-a" >/dev/null 2>&1; then
    ok "refused, the volume is empty and no node runs: $text"; echo "$out" | tail -n 1 | sed 's/^/  | /'
  else bad "$text (rc=$rc, files: $(data_files)): $out"; fi
}

t19() { echo "== t19 both copies are lost, and an RDB backup goes into a new pair"
  local out rc mode f="$WORK/backup.rdb" bin='a\x00b\xff' args only
  for mode in aof rdb; do
    echo "  -- --persistence $mode"
    fresh --persistence $mode || return
    fill a 1000 base:
    q a eval "redis.call('SET', 'bin', '$bin') redis.call('HSET', 'h', 'f', 'v') redis.call('SELECT', 3) redis.call('SET', 'db3', 'x')" 0 >/dev/null
    q a set keep v ex 3600 >/dev/null; q a set gone v ex 4 >/dev/null
    save_rdb a "$f"; q a set after-the-backup 1 >/dev/null
    [ "$(q a exists gone)" = 1 ] || { bad "the short-lived key expired before the snapshot"; return; }
    lose a b; sleep 5
    out=$(node_up a primary --restore "$f" 2>&1); rc=$?; echo "$out" | sed "s#$WORK#.work#g; s/^/  | /"
    [ $rc = 0 ] && echo "$out" | grep -q 'restored 1004 keys from .*, without 1 that had expired' && ok "up --restore reports the 1004 keys that were valid, and the one that expired" || { bad "up --restore (rc=$rc)"; return; }
    # shellcheck disable=SC2016
    [ "$(q a dbsize)" = 1003 ] && [ "$(q a -n 3 get db3)" = x ] && [ "$(q a eval "return redis.call('GET', 'bin') == '$bin' and 1 or 0" 0)" = 1 ] && [ "$(q a ttl keep)" -gt 3000 ] && [ "$(q a exists after-the-backup)" = 0 ] && ok "content, database number and expiry came back" || bad "restored content"
    out=$($CT exec "$RIG-a" sh -c 'find /data ! -user valkey; find /data -type f ! -perm 600; ls -A /data | tr "\n" " "')
    [ "$mode" = aof ] && args='appendonlydir valkeyduet.conf ' || args='dump.rdb valkeyduet.conf '
    [ "$out" = "$args" ] && ok "the files belong to valkey, have mode 600 and are the expected ones: $out" || bad "files: $out"
    node_up b replica >/dev/null 2>&1 && wait_healthy && check "a replica that starts empty copies it, verify says IDENTICAL" Va verify --wait 30 || bad "replica"
    q a set new 1 >/dev/null; same_offset 10
    $CT restart -t 20 "$RIG-a" >/dev/null; $P until a 30 PONG ping >/dev/null
    wait_healthy && [ "$(q a dbsize)" = 1004 ] && ok "the restored primary restarts with its keys and a new write" || bad "restart: $(q a dbsize) keys"
    out=$(node_up a primary --restore "$f" 2>&1); rc=$?
    [ $rc = 1 ] && [ "$(q a dbsize)" = 1004 ] && ok "--restore on the running node changes nothing" || bad "running node (rc=$rc): $out"
    Va down >/dev/null
    out=$(node_up a primary --restore "$f" 2>&1); rc=$?
    [ $rc = 1 ] && echo "$out" | grep -q 'belongs to a node' && ok "--restore on a volume with a role is refused" || bad "volume in use (rc=$rc): $out"
    node_up a primary >/dev/null 2>&1 && wait_healthy && [ "$(q a dbsize)" = 1004 ] && ok "that volume still has all its keys" || bad "volume after the refusal"
  done

  echo "  -- the other node is still there"
  UP_EXTRA=''
  lose a
  restore_refused "the peer answers" 'the other node answers' "$f"
  lose b

  echo "  -- files that cannot be loaded"
  python3 - "$f" "$WORK" <<'PY'
import sys
data, out = open(sys.argv[1], "rb").read(), sys.argv[2]
def write(name, text):
    with open(out + "/" + name, "wb") as f:
        f.write(text)
write("half.rdb", data[:len(data) // 2])
write("tail.rdb", data[:-1])
write("flipped.rdb", data[:-60] + bytes([data[-60] ^ 1]) + data[-59:])
write("text.rdb", b"not a snapshot\n" * 20)
# No checksum, so that only the version is wrong.
write("newer.rdb", data[:6] + b"999" + data[9:-8] + bytes(8))
PY
  # the volume of the last attempt is still there and empty
  restore_refused "half of the file" 'damaged' "$WORK/half.rdb"
  restore_refused "the last byte is missing" 'damaged' "$WORK/tail.rdb"
  restore_refused "one bit differs" 'damaged' "$WORK/flipped.rdb"
  restore_refused "not an RDB file" 'damaged or not an RDB file' "$WORK/text.rdb"
  restore_refused "a newer RDB version" 'RDB format version 999' "$WORK/newer.rdb"
  restore_refused "a newer RDB version with --persistence rdb" 'RDB format version 999' "$WORK/newer.rdb" --persistence rdb

  echo "  -- a volume that is not empty"
  on_volume 'echo precious > /data/dump.rdb'
  out=$(node_up a primary --restore "$f" 2>&1); rc=$?
  [ $rc = 1 ] && [ "$(on_volume 'cat /data/dump.rdb')" = precious ] && ok "other data are refused and stay: $(echo "$out" | tail -n 1)" || bad "foreign data (rc=$rc): $out"
  on_volume 'rm /data/dump.rdb'

  echo "  -- the restore is killed half way"
  # The same container as in \`up --restore\`, but its input stops in the middle.
  args=$(node_up a primary --restore "$f" --dry-run | head -n 1); args=${args% < *}
  # shellcheck disable=SC2086
  { head -c 1000 "$f"; sleep 20; } | $args >/dev/null 2>&1 &
  for _ in $(seq 50); do $CT exec "$RIG-a-restore" test -s /data/valkeyduet-restore/dump.rdb 2>/dev/null && break; sleep 0.2; done
  out=$(node_up a primary --restore "$f" 2>&1); rc=$?
  [ $rc = 1 ] && echo "$out" | grep -q 'may still run' && ok "a second --restore at the same time is refused" || bad "two restores (rc=$rc): $out"
  $CT kill -s KILL "$RIG-a-restore" >/dev/null; wait
  [ "$(data_files)" = "valkeyduet-restore " ] || bad "files after the kill: $(data_files)"
  out=$(node_up a primary 2>&1); rc=$?
  [ $rc = 1 ] && echo "$out" | grep -q 'interrupted --restore' && ok "up without --restore does not start empty on it" || bad "up after the kill (rc=$rc): $out"
  ln -sf backup.rdb "$WORK/latest.rdb"
  out=$(node_up a primary --restore "$WORK/latest.rdb" 2>&1); rc=$?
  [ $rc = 0 ] && [ "$(q a dbsize)" = 1003 ] && ok "the same command again completes, here through a symlink" || bad "second attempt (rc=$rc): $out"

  echo "  -- the snapshot that rejoin kept"
  node_up b replica >/dev/null 2>&1 && wait_healthy || { bad "replica"; return; }
  linkcut; q a set only-a:1 1 >/dev/null; $CT kill -s KILL "$RIG-a" >/dev/null; linkheal
  promote_disconnected || return
  q b set only-b:1 1 >/dev/null
  open_returning_primary || return
  Va rejoin --yes --no-diff >/dev/null || { bad "rejoin of the restored node"; return; }
  check "the restored node rejoins, verify says IDENTICAL" Va verify --wait 30
  only=$($CT exec "$RIG-a" sh -c 'ls /data/valkeyduet-backup')
  $CT exec "$RIG-a" cat "/data/valkeyduet-backup/$only" > "$f"
  lose a b
  out=$(node_up a primary --restore "$f" 2>&1); rc=$?; echo "$out" | tail -n 2 | sed "s#$WORK#.work#g; s/^/  | /"
  [ $rc = 0 ] && [ "$(q a exists only-a:1)" = 1 ] && [ "$(q a exists only-b:1)" = 0 ] && ok "it opens as a new primary with the write that only the old primary had" || bad "snapshot of rejoin (rc=$rc)"
}

echo "valkeyduet scenarios: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
T_RUN=$(ms)
rig_up || { echo "rig failed"; exit 2; }
echo "two nodes started in $(( $(ms) - T_RUN )) ms"
image_header
for t in "$@"; do run_scenario "$t"; done
echo "== result: $PASS ok, $FAIL failed ($(( ($(ms) - T_RUN) / 1000 )) s)"
[ "${KEEP:-0}" = 1 ] || rig_clean
[ "$FAIL" = 0 ] || exit 1
[ "$PASS" -gt 0 ] || { echo "no checks ran (all selected scenarios skipped)" >&2; exit 77; }
