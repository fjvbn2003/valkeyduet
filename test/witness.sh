#!/usr/bin/env bash
# Automatic failover with a witness, on two real Valkey nodes. This is the end-to-end check of the
# feature, not a fault campaign: every fault is a clean one, and all processes share one machine.
#
#   test/witness.sh                all scenarios
#   test/witness.sh w02 w05        only these
#   RUNS=3 test/witness.sh w02     fewer repetitions of the primary's death (default 10)
#   HOLD=1 test/witness.sh         start the rig, print how to use it, and wait for Ctrl+C
cd "$(dirname "$0")/.." || exit 2
ALL="w01 w02 w03 w04 w05 w06 w07 w08 w09 w10 w11 w12 w13 w14"
RUNS=${RUNS:-10}
LOAD=0
for s in "$@"; do case " $ALL " in *" $s "*) ;; *) echo "unknown scenario $s, expected some of: $ALL" >&2; exit 2 ;; esac; done
# shellcheck source=test/lib.sh
. test/lib.sh
# shellcheck source=test/witness_lib.sh
. test/witness_lib.sh

# accepts a|b: a write through the published port is accepted, WAIT or not
accepts() { $C write --node "$(client_node "$1")" --node "$(client_node "$1")" --seconds 0.1 --rate 100 --prefix probe: \
  --out "$WORK/probe" | python3 -c 'import json, sys; sys.exit(json.load(sys.stdin)["accepted"] == 0)'; }
refuses() { ! accepts "$1"; }
until_accepts() { local n=$(( $2 * 5 )); for _ in $(seq $n); do accepts "$1" && return 0; sleep 0.2; done; return 1; }
client_start() { # client_start SECONDS LOG: the writing client begins on the present primary, with keys of its own
  local p; p=$(record primary)
  LOAD=$((LOAD + 1))
  $C write --node "$(client_node "$p")" --node "$(client_node "$(other_of "$p")")" --prefix "w$LOAD:" --seconds "$1" --out "$WORK/$2" > "$WORK/$2.json" &
  CLIENT=$!
}
# client_check a|b LOG: which writes of the last client that node holds
client_check() { $C check --node "$(client_node "$1")" --prefix "w$LOAD:" --out "$WORK/$2"; }
is() { [ "$1" = "$2" ] || { echo "        got '$1', expected '$2'" >&2; return 1; }; }

w01() {
  echo "w01 a fresh pair under a witness"
  check "PAIR is recorded with A as the primary" paired 5 a
  check "the primary accepts writes" accepts a
  check "the replica refuses writes" refuses b
  check "the write gate is closed in PAIR (min-replicas-to-write 1)" is "$(q a config get min-replicas-to-write | tail -1)" 1
  local cmd out rc
  for cmd in "switch" "promote --plan" "promote --plan --solo" "rejoin" "rejoin --yes"; do
    # shellcheck disable=SC2086
    out=$($V ${cmd%% *} --name "${RIG}-b" ${cmd#"${cmd%% *}"} 2>&1)
    check "valkeyduet $cmd is refused" is "$? $(echo "$out" | grep -c 'under a witness')" "1 1"
  done
  out=$(node_up b replica 2>&1)
  check "valkeyduet up without --witness is refused" is "$? $(echo "$out" | grep -c 'under a witness')" "1 1"
  check "duetwitness status is healthy" op status
  for cmd in a b; do
    out=$($D status --witness "127.0.0.1:$WPORT" --key-file "$KEYS/$cmd.key"); rc=$?
    check "and shows both nodes with the key of node $cmd" is "$rc $(echo "$out" | grep -c ' keys, process ')" "0 2"
  done
}

# The rate is limited, so that the numbers compare the outage and not the speed of this machine.
w02() {
  echo "w02 the primary is killed under load, $RUNS times"
  local i old new out last now sum="$WORK/w02.gaps"
  : > "$sum"
  for i in $(seq "$RUNS"); do
    old=$(record primary); new=$(other_of "$old")
    client_start 24 w02
    sleep 3
    $CT kill "${RIG}-$old" >/dev/null
    wait "$CLIENT"
    out=$(client_check "$new" w02)
    last=$(jf last_write_on < "$WORK/w02.json"); now=$(record primary)
    jf longest_gap_ms < "$WORK/w02.json" >> "$sum"
    echo "        run $i, $old killed: no accepted write for $(tail -1 "$sum") ms, $out, last write on $last, record $now"
    check "run $i: $new took over and the client went on there" is "$last $now" "$new $new"
    check "run $i: no confirmed write is missing" is "$(echo "$out" | jf confirmed_missing)" 0
    node_back "$old"; sleep 3
    check "run $i: the old primary came back read-only" is "$(inf "$old" role) $(inf "$old" master_host)" "slave 127.0.0.1"
    rejoin "$old" > "$WORK/rejoin.out" 2>&1 || cat "$WORK/rejoin.out"
    check "run $i: after the rejoin the pair is in PAIR again" paired 30 "$new"
  done
  python3 -c 'import statistics, sys
v = sorted(int(x) for x in open(sys.argv[1]))
print("        time without an accepted write, %d runs: median %d ms, min %d ms, max %d ms" % (len(v), statistics.median(v), v[0], v[-1]))' "$sum"
}

w03() {
  echo "w03 the replica is killed and comes back"
  local p r gen; p=$(record primary); r=$(other_of "$p"); gen=$(record gen)
  client_start 14 w03
  sleep 2
  $CT kill "${RIG}-$r" >/dev/null
  check "the primary goes on alone" record_until 10 SOLO "$p"
  sleep 1
  node_back "$r"
  check "the replica is eligible again without an operator" paired 30 "$p"
  wait "$CLIENT"
  echo "        no accepted write for $(jf longest_gap_ms < "$WORK/w03.json") ms"
  check "both changes are recorded" is "$(( $(record gen) - gen ))" 2
  check "no accepted write is missing on the replica" is "$(client_check "$r" w03 | jf plain_missing)" 0
}

w04() {
  echo "w04 the witness is down, then the primary dies"
  local p r; p=$(record primary); r=$(other_of "$p")
  halt witness
  sleep 6
  check "the primary still accepts writes" accepts "$p"
  check "/primary is still 200" http_until 1 "$(port_of HPORT "$p")/primary=200" "$(port_of HPORT "$p")/health=503"
  $CT kill "${RIG}-$p" >/dev/null
  sleep 20
  check "without the witness nobody is promoted" is "$(inf "$r" role)" slave
  witness_start
  check "with the witness back the replica takes over" record_until 15 SOLO "$r"
  check "and accepts writes" until_accepts "$r" 20
  node_back "$p"; sleep 3; rejoin "$p" > "$WORK/rejoin.out" 2>&1 || cat "$WORK/rejoin.out"
  check "the pair is in PAIR again" paired 30 "$r"
}

w05() {
  echo "w05 the link between the nodes is cut, both reach the witness"
  local p r; p=$(record primary); r=$(other_of "$p")
  client_start 24 w05
  sleep 2
  linkcut || bad "could not cut the link"
  check "the primary asks first and goes on alone" record_until 15 SOLO "$p"
  sleep 12
  check "the other node refuses writes" refuses "$r"
  check "and is still a replica" is "$(inf "$r" role)" slave
  wait "$CLIENT"
  echo "        no accepted write for $(jf longest_gap_ms < "$WORK/w05.json") ms"
  linkheal || bad "could not restore the link"
  check "the pair is in PAIR again" paired 40 "$p"
  check "no accepted write is missing on the replica" is "$(client_check "$r" w05 | jf plain_missing)" 0
}

w06() {
  echo "w06 the primary is cut off from the replica and from the witness"
  local p r; p=$(record primary); r=$(other_of "$p")
  client_start 26 w06
  sleep 2
  witness_cut "$p"
  linkcut || bad "could not cut the link"
  check "the replica takes over" record_until 15 SOLO "$r"
  check "and accepts writes" until_accepts "$r" 20
  check "the old primary refuses clients" refuses "$p"
  check "/primary is 200 on one node only" http_until 5 "$(port_of HPORT "$r")/primary=200" "$(port_of HPORT "$p")/primary=503"
  wait "$CLIENT"
  local out; out=$(client_check "$r" w06)
  echo "        no accepted write for $(jf longest_gap_ms < "$WORK/w06.json") ms, $out"
  check "no confirmed write is missing" is "$(echo "$out" | jf confirmed_missing)" 0
  witness_heal "$p"
  linkheal || bad "could not restore the link"
  sleep 5
  check "the old primary gave up its role" is "$(inf "$p" role) $(inf "$p" master_host)" "slave 127.0.0.1"
  check "and still refuses clients" refuses "$p"
  rejoin "$p" > "$WORK/rejoin.out" 2>&1 || cat "$WORK/rejoin.out"
  check "the pair is in PAIR again" paired 30 "$r"
}

w07() {
  echo "w07 planned switch under load, both directions"
  local i p r out
  for i in 1 2; do
    p=$(record primary); r=$(other_of "$p")
    client_start 10 w07
    sleep 3
    out=$(op switch)
    check "switch $i: $out" is "$?" 0
    check "switch $i: the pair is in PAIR with $r" paired 10 "$r"
    wait "$CLIENT"
    out=$(client_check "$r" w07)
    echo "        no accepted write for $(jf longest_gap_ms < "$WORK/w07.json") ms, $out"
    check "switch $i: no write is missing" is "$(echo "$out" | jf confirmed_missing) $(echo "$out" | jf plain_missing)" "0 0"
  done
}

w08() {
  echo "w08 the witness restarts, and loses its file"
  local p gen; p=$(record primary); gen=$(record gen)
  halt witness KILL
  witness_start
  check "after a restart the record is the same" record_until 10 PAIR "$p"
  check "with the same generation" is "$(record gen)" "$gen"
  halt witness
  echo '{"gen":' > "$WORK/witness/pair.json"
  witness_start
  sleep 3
  check "a damaged record is reported" is "$(op status --json | jf reasons)" "['not_paired', 'unreadable']"
  check "the primary still accepts writes" accepts "$p"
  check "init refuses the node that is not the primary" is "$(op init --primary "$(other_of "$p")" | grep -c REFUSED)" 1
  check "init with the primary is accepted" op init --primary "$p"
  check "the pair is in PAIR again" paired 30 "$p"
  check "with a higher generation" test "$(record gen)" -gt "$gen"
}

w09() {
  echo "w09 a node comes back with a torn append-only file"
  local p r out; p=$(record primary); r=$(other_of "$p")
  $CT kill "${RIG}-$r" >/dev/null
  tear "$r"; node_back "$r"
  check "the primary goes on alone" record_until 10 SOLO "$p"
  sleep 5
  check "the replica does not start and says why" test -n "$($CT logs --tail 3 "${RIG}-$r" 2>&1 | grep 'AOF verification failed')"
  out=$(op status); check "status names the node" test -n "$(echo "$out" | grep "^$r .*Valkey does not answer")"
  new_data "$r" > "$WORK/new.out" 2>&1 || cat "$WORK/new.out"
  check "on an empty directory it is eligible again by itself" paired 40 "$p"
  tear_primary "$p" "$r"
}
tear_primary() { # the same for the node that was the primary
  $CT kill "${RIG}-$1" >/dev/null
  tear "$1"
  check "the other node takes over" record_until 15 SOLO "$2"
  check "and accepts writes" until_accepts "$2" 20
  new_data "$1" > "$WORK/new.out" 2>&1 || cat "$WORK/new.out"
  sleep 4
  check "the old primary waits for a person" is "$(inf "$1" master_host)" 127.0.0.1
  rejoin "$1" > "$WORK/rejoin.out" 2>&1 || cat "$WORK/rejoin.out"
  check "after the rejoin the pair is in PAIR again" paired 30 "$2"
}

w10() {
  echo "w10 the primary is lost, and so is the file of the witness"
  local p r out; p=$(record primary); r=$(other_of "$p")
  halt witness
  $CT kill "${RIG}-$p" >/dev/null
  mv "$WORK/witness/pair.json" "$WORK/lost.json"
  witness_start; sleep 7
  out=$(op force --node "$r" 2>&1); check "force points to init" is "$? $(echo "$out" | grep -c 'duetwitness init')" "1 1"
  out=$(op init --primary "$r"); check "init refuses while a node is silent" is "$? $(echo "$out" | grep -c 'peer-fenced')" "1 1"
  check "init for the surviving node" op init --primary "$r" --peer-fenced TEST-1 --accept-data-loss
  check "it becomes the primary" until_accepts "$r" 25
  node_back "$p"; sleep 4
  check "the old primary comes back read-only" is "$(inf "$p" role) $(inf "$p" master_host)" "slave 127.0.0.1"
  rejoin "$p" > "$WORK/rejoin.out" 2>&1 || cat "$WORK/rejoin.out"
  check "the pair is in PAIR again" paired 30 "$r"
}

w11() {
  echo "w11 there is one agent per container"
  local out
  out=$($D node --witness "127.0.0.1:$RPORT_a" --key-file "$KEYS/a.key" --name "${RIG}-a" --state "$WORK/second" \
    --listen "127.0.0.1:$(free_port)" --experimental-automatic 2>&1)
  check "a second agent with another state directory is refused" is "$? $(echo "$out" | grep -c 'exactly one')" "1 1"
}

w12() {
  echo "w12 leave the witness and come back"
  local p r n; p=$(record primary); r=$(other_of "$p")
  q "$p" set left behind >/dev/null
  halt agent-a; halt agent-b
  for n in $r $p; do
    $V down --name "${RIG}-$n" >/dev/null 2>&1
    node_up "$n" replica --without-witness > "$WORK/leave.out" 2>&1 || cat "$WORK/leave.out"
  done
  check "both nodes keep their roles" is "$(inf "$p" role) $(inf "$r" role)" "master slave"
  check "valkeyduet status is healthy" wait_healthy
  check "the primary accepts writes without an agent" accepts "$p"
  halt witness
  for n in a b; do $V down --name "${RIG}-$n" >/dev/null 2>&1; done
  for n in a b; do node_up "$n" replica --witness > "$WORK/back.out" 2>&1 || cat "$WORK/back.out"; done
  mv "$WORK/witness/pair.json" "$WORK/left.json"
  witness_start
  STATE_SET=-new
  for n in a b; do agent_start "$n" --experimental-automatic; done
  for _ in $(seq 50); do op init --primary "$p" > "$WORK/init.out" 2>&1 && break; sleep 0.2; done
  check "the pair is in PAIR again" paired 40 "$p"
  check "with its data" is "$(q "$r" get left)" behind
}

w13() {
  echo "w13 both servers lose power"
  local p r out rc; p=$(record primary); r=$(other_of "$p")
  q "$p" set last "seen by both" >/dev/null; sleep 1
  $CT kill "${RIG}-$p" "${RIG}-$r" >/dev/null
  node_back "$r"; node_back "$p"
  sleep 20
  check "nobody accepts writes" is "$(refuses "$p" && refuses "$r" && echo none)" none
  out=$(op status); rc=$?
  check "status says that a person has to decide" is "$rc $(echo "$out" | grep -c 'no node accepts writes')" "1 1"
  out=$($V verify --name "${RIG}-$p" 2>&1); rc=$?
  check "the copies can be compared: $(echo "$out" | tail -1)" is "$rc" 0
  out=$(op force --node "$p"); echo "$out" | sed 's/^/        /'
  local n; n=$(q "$p" dbsize | tr -d '\r')
  check "force shows the key counts of both nodes first" is "$(echo "$out" | grep -c " $n keys")" 2
  check "a person decides" op force --node "$p" --peer-fenced TEST-1 --accept-data-loss
  check "the node accepts writes" until_accepts "$p" 25
  check "the pair is in PAIR again" paired 40 "$p"
  check "with its data" is "$(q "$r" get last)" "seen by both"
}

# The fault has to fall between two steps of a second, so it is tried a few times. The network goes first,
# because the kernel of a server that is lost closes no connection.
w14() {
  echo "w14 the other server is lost while a switch hands over to it"
  local p r i job state ip
  for i in 1 2 3 4 5 6 7 8; do
    p=$(record primary); r=$(other_of "$p"); ip=$IP_A; [ "$r" = b ] && ip=$IP_B
    q "$p" set "w14:$i" kept >/dev/null; sleep "1.$i"
    op switch --timeout 2 > "$WORK/switch.out" 2>&1 &
    job=$!
    record_until 5 SWITCHING >/dev/null 2>&1
    $CT network disconnect "${RIG}-link" "${RIG}-$r"; $CT kill "${RIG}-$r" >/dev/null
    wait "$job"
    sleep 5
    state=$(inf "$p" master_failover_state)
    [ "$state" = failover-in-progress ] && break
    node_back "$r"; $CT network connect --ip "$ip" "${RIG}-link" "${RIG}-$r"
    for _ in 1 2 3 4 5 6; do paired 10 "$p" 2>/dev/null && break; rejoin "$r" >/dev/null 2>&1; done
  done
  [ "$state" = failover-in-progress ] || { skip_scenario "the fault did not fall into the handover in $i tries"; return 0; }
  ok "try $i: the old primary waits for a server that is gone"
  check "it refuses writes" refuses "$p"
  check "a person decides" op force --node "$p" --peer-fenced TEST-1 --accept-data-loss
  check "it accepts writes" until_accepts "$p" 10
  check "with its data" is "$(q "$p" get "w14:$i")" kept
  node_back "$r"; $CT network connect --ip "$ip" "${RIG}-link" "${RIG}-$r"
  check "the pair is in PAIR again" paired 40 "$p"
}

echo "valkeyduet with a witness: $($CT --version), image $IMG, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
env_header
witness_rig || { echo "the rig did not start" >&2; tail -n 5 "$WORK"/*.log >&2; exit 1; }
image_header
if [ "${HOLD:-0}" = 1 ]; then
  echo "status:   $D status --witness 127.0.0.1:$WPORT --key-file $KEYS/operator.key"
  echo "roles:    http://127.0.0.1:$HPORT_a/state  http://127.0.0.1:$HPORT_b/state"
  echo "nodes:    ${RIG}-a on port $PA, ${RIG}-b on port $PB, password in $WORK/conf-a/admin.pw and conf-b"
  echo "logs:     $WORK/{witness,agent-a,agent-b}.log, processes in $PIDS"
  echo "cut:      echo 1 > $WORK/cut-a   (agent a no longer reaches the witness; remove the file to heal)"
  echo "Ctrl+C stops and removes everything."
  while :; do sleep 1; done
fi
# shellcheck disable=SC2086
[ "$#" -gt 0 ] || set -- $ALL
for s in "$@"; do
  run_scenario "$s"
done
echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ] || { [ "${KEEP:-0}" = 1 ] || tail -n 40 "$WORK"/agent-a.log "$WORK"/agent-b.log "$WORK"/witness.log; exit 1; }
