# Test rig for duetwitness: the pair of test/lib.sh started with --witness, a witness and one agent per
# node as processes on this machine. Each agent reaches the witness through its own small relay, so
# that one link can be cut without the others. Source this file after test/lib.sh.
# shellcheck shell=bash
D="python3 $ROOT/bin/duetwitness"
C="python3 $ROOT/test/witness_client.py"
NODE_EXTRA=${DUETWITNESS_NODE_EXTRA:-}
KEYS=$WORK/keys
PIDS=$WORK/pids
STATE_SET=''        # a suffix, for a second set of state directories of the agents
# port_of reads the last four, which ShellCheck cannot see. A directive covers only the next command.
# shellcheck disable=SC2034
WPORT=$(free_port) RPORT_a=$(free_port) RPORT_b=$(free_port) HPORT_a=$(free_port) HPORT_b=$(free_port)
# shellcheck disable=SC2034
readonly KEYS PIDS WPORT RPORT_a RPORT_b HPORT_a HPORT_b
mkdir -p "$PIDS"
port_of() { eval "echo \$$1_$2"; }

# start NAME COMMAND...: a background process with its log in $WORK/NAME.log. halt NAME [SIGNAL] ends it.
start() {
  local name=$1; shift
  "$@" >> "$WORK/$name.log" 2>&1 &
  echo $! > "$PIDS/$name"
}
halt() {
  local pid
  [ -s "$PIDS/$1" ] || return 0
  pid=$(cat "$PIDS/$1")
  : > "$PIDS/$1"
  kill -s "${2:-TERM}" "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  return 0
}
halt_all() { local f; for f in "$PIDS"/*; do [ -s "$f" ] && halt "${f##*/}"; done; return 0; }

# shellcheck disable=SC2086
witness_start() { start witness $D witness --keys "$KEYS/witness.keys" --state "$WORK/witness" --listen "127.0.0.1:$WPORT"; }
# agent_start a|b [options]
# shellcheck disable=SC2086
agent_start() {
  local n=$1; shift
  start "agent-$n" $D node --witness "127.0.0.1:$(port_of RPORT "$n")" --key-file "$KEYS/$n.key" --name "${RIG}-$n" \
    --state "$WORK/agent-$n$STATE_SET" --listen "127.0.0.1:$(port_of HPORT "$n")" $NODE_EXTRA "$@"
}
op() { local c=$1; shift; $D "$c" --witness "127.0.0.1:$WPORT" --key-file "$KEYS/operator.key" "$@"; }
# witness_cut a|b: that agent no longer reaches the witness. A cut is a file, 1 in it means cut.
witness_cut() { echo 1 > "$WORK/cut-$1"; }
witness_heal() { mv "$WORK/cut-$1" "$WORK/healed-$1"; }
record() { op status --json | jf "record.$1"; }     # record gen|mode|primary

# record_until SECONDS MODE [PRIMARY]
record_until() {
  local n=$(( $1 * 5 ))
  for _ in $(seq $n); do
    [ "$(record mode)" = "$2" ] && { [ -z "${3:-}" ] || [ "$(record primary)" = "$3" ]; } && return 0
    sleep 0.2
  done
  echo "record is $(record mode) $(record primary), expected $2 ${3:-}" >&2
  return 1
}
# paired SECONDS PRIMARY: PAIR is recorded and both nodes answer with the roles that go with it
paired() {
  local other=b; [ "$2" = b ] && other=a
  record_until "$1" PAIR "$2" && http_until 10 "$(port_of HPORT "$2")/primary=200" "$(port_of HPORT "$other")/replica=200" \
    "$(port_of HPORT "$other")/primary=503" >/dev/null
}

# witness_rig: fresh pair, witness, agents in automatic mode, A recorded as the primary, then PAIR
witness_rig() {
  local n
  rig_down
  $CT network create --subnet "$LINK_SUBNET" "${RIG}-link" >/dev/null || return 1
  $CT network create "${RIG}-lan-a" >/dev/null || return 1
  $CT network create "${RIG}-lan-b" >/dev/null || return 1
  [ -s "$WORK/secret" ] || (umask 077; $V secret > "$WORK/secret")
  node_up a primary --witness > "$WORK/up-a.out" 2>&1 || { cat "$WORK/up-a.out" >&2; return 1; }
  node_up b replica --witness > "$WORK/up-b.out" 2>&1 || { cat "$WORK/up-b.out" >&2; return 1; }
  if [ -n "${VALKEYDUET_TEST_MEMORY:-}" ]; then
    for n in a b; do    # Podman takes one container at a time
      $CT update --memory "$VALKEYDUET_TEST_MEMORY" --memory-swap "$VALKEYDUET_TEST_MEMORY" "${RIG}-$n" >/dev/null || return 1
    done
  fi
  [ -d "$KEYS" ] || $D keygen --cluster pair --out "$KEYS" >/dev/null || return 1
  witness_start
  for n in a b; do
    # shellcheck disable=SC2086
    start "relay-$n" $C relay "$(port_of RPORT $n)" "127.0.0.1:$WPORT" "$WORK/cut-$n"
    agent_start $n --experimental-automatic
  done
  for _ in $(seq 100); do op init --primary a > "$WORK/init.out" 2>&1 && break; sleep 0.2; done
  paired 60 a
}
# node_back a|b: a container that was killed by hand stays down until then. The runtime can need a moment to
# give back the published port of the one that was killed.
node_back() {
  for _ in 1 2 3 4 5; do
    $CT start "${RIG}-$1" >/dev/null && return 0
    sleep 2
  done
  bad "could not start node $1"
  return 1
}
rejoin() { $D rejoin --key-file "$KEYS/$1.key" --name "${RIG}-$1" --state "$WORK/agent-$1$STATE_SET" --yes; }
# in_data a|b COMMAND: a shell command on the data of a node that is stopped
in_data() { $CT run --rm --pull never -v "${RIG}-$1-data:/d" --entrypoint sh "$IMG" -c "$2"; }
# tear a|b: an incomplete command at the end of the append-only file, as after a power cut
# shellcheck disable=SC2016
tear() { in_data "$1" 'printf "*3\r\n\$3\r\nSET\r\n\$1" >> "$(ls /d/appendonlydir/*.incr.aof | tail -1)"'; }
# new_data a|b: keep the old files aside and start the node as a replica on an empty directory
new_data() {
  $V down --name "${RIG}-$1" || return 1
  in_data "$1" 'cd /d && mkdir old && for f in *; do [ "$f" = old ] || mv "$f" old/; done' || return 1
  node_up "$1" replica --witness
}
other_of() { if [ "$1" = a ]; then echo b; else echo a; fi; }
client_node() { local p=$PA; [ "$1" = b ] && p=$PB; echo "$1:$p:$WORK/conf-$1/admin.pw"; }

witness_exit() {
  local result=$?
  trap '' INT TERM
  halt_all
  serve_stop
  finish_sandbox || result=1
  exit "$result"
}
trap witness_exit EXIT
