#!/bin/bash
# The configurations of docs/routing.md, run as they are shipped in examples/routing/.
#
#   test/routing.sh [haproxy] [keepalived] [systemd]      default: all three
#
#   haproxy     two nodes, two `valkeyduet serve` and one HAProxy. Without HAProxy only
#               the answers of `serve` are checked, and the part counts as skipped.
#   keepalived  two network namespaces and a keepalived in each. Linux, root or
#               passwordless sudo, iproute2 and curl. /primary comes from a stand-in.
#   systemd     systemd-analyze verify, and the unit in the systemd user session if there is one.
#
# Only addresses, ports, paths and the container name are replaced, and every
# replacement is printed. Exit status: 0 all parts ran, 1 a check failed,
# 77 nothing failed but a part was skipped (it says which and why).
set -u
cd "$(dirname "$0")/.." || exit 2
[ "$#" -gt 0 ] || set -- haproxy keepalived systemd
for part in "$@"; do
  case $part in haproxy|keepalived|systemd) ;; *) echo "unknown part: $part" >&2; exit 2 ;; esac
done
EX=examples/routing
echo "== the examples and the documentation show the same text"
python3 -B test/test_routing_examples.py || exit 1

PATH="$PATH:/usr/sbin:/sbin"
CT=${VALKEYDUET_RUNTIME:-$(command -v podman >/dev/null 2>&1 && echo podman || echo docker)}
if ! "$CT" info >/dev/null 2>&1; then
  echo "skipped: $CT is not installed or does not answer. Only the static checks ran."
  exit 77
fi
. test/lib.sh
B="python3 -B $ROOT/test/balancer.py"
SUDO=
[ "$(id -u)" = 0 ] || SUDO="sudo -n"
SKIPPED=
UNIT=
NS_A='' NS_B=''
JOBS=

skip_part() { SKIPPED="$SKIPPED $1"; shift; echo "  skipped: $*"; }
# show FILE LABEL [LINES]: the end of a log, for the reader of a failed run
show() { [ ! -s "$1" ] || tail -n "${3:-60}" "$1" | sed "s#$WORK#.work#g; s/^/  | $2: /"; }

# end PID...: ask processes this script started to stop, and make sure
end() {
  local pid
  for pid in "$@"; do
    kill "$pid" 2>/dev/null
    for _ in $(seq 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
    kill -KILL "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
  done
  return 0
}
unit_remove() {
  [ -n "$UNIT" ] || return 0
  systemctl --user disable --now "$UNIT" >/dev/null 2>&1
  rm -f "$UNIT_DIR/$UNIT" "$UNIT_DIR/$UNIT.d/runtime.conf"
  rmdir "$UNIT_DIR/$UNIT.d"
  systemctl --user reset-failed "$UNIT" >/dev/null 2>&1
  systemctl --user daemon-reload
  UNIT=
}
namespaces_remove() {
  local ns pids
  for ns in $NS_A $NS_B; do
    # keepalived first gets SIGTERM, on which it takes its address away and ends its children
    pids=$($SUDO ip netns pids "$ns" 2>/dev/null)
    # shellcheck disable=SC2086
    [ -z "$pids" ] || { $SUDO kill $pids 2>/dev/null; sleep 2; }
    pids=$($SUDO ip netns pids "$ns" 2>/dev/null)
    # shellcheck disable=SC2086
    [ -z "$pids" ] || $SUDO kill -KILL $pids 2>/dev/null
    $SUDO ip netns del "$ns"
  done
  NS_A='' NS_B=''
}
routing_exit() {
  local result=$?
  trap - INT TERM
  touch "$WORK/clients.log.stop" "$WORK/holders.log.stop"
  # shellcheck disable=SC2086
  end $JOBS
  unit_remove
  namespaces_remove
  (exit "$result"); sandbox_exit
}
trap routing_exit EXIT

# Two addresses of this machine, because the example asks both servers on the same check port.
if [ "$(uname -s)" = Linux ]; then ADDR_A=127.0.0.11 ADDR_B=127.0.0.12; else ADDR_A=127.0.0.1 ADDR_B='[::1]'; fi
# Docker can forward a published port to the address on the link network. Cutting the link then also cuts
# off the clients. A network without a way out never gets the port.
# shellcheck disable=SC2034
[ "$CT" != docker ] || LINK_OPTS=--internal
# As in lib.sh, but each node publishes on its own address.
# shellcheck disable=SC2046
node_up() {
  local n=$1 r=$2 addr=$ADDR_A; shift 2
  [ "$n" = a ] || addr=$ADDR_B
  $V up --role "$r" $(node_opts "$n" | sed "s#--publish 127.0.0.1:#--publish $addr:#") "$@"
}
# The clients log in as an application would, not as the administrator.
app_login() {
  local password
  [ ! -s "$WORK/app.conf" ] || return 0
  password=$(python3 -c 'import secrets; print(secrets.token_hex(16))')
  (umask 077; echo "user app on >$password ~* &* +@all" > "$WORK/app.conf")
  export VALKEYDUET_TEST_LOGIN="app:$password"
  UP_EXTRA="$UP_EXTRA --extra-config $WORK/app.conf"
}
pair_up() {
  app_login
  rig_up || { bad "could not build the pair"; return 1; }
  image_header
}
# serve_up a|b: `serve` with the intervals it is shipped with
serve_up() {
  local addr=$ADDR_A
  [ "$1" = a ] || addr=$ADDR_B
  $V serve --name "$RIG-$1" --listen "$addr:$HP" > "$WORK/serve-$1.log" 2>&1 &
  SERVERS="$SERVERS $!"
}
# promote_side a|b: the operator's two steps, after the replica has noticed that the link is down
promote_side() {
  local plan code
  for _ in $(seq 40); do [ "$(inf "$1" master_link_status)" = down ] && break; sleep 1; done
  plan=$($V promote --name "$RIG-$1" --plan 2>&1) || { echo "$plan"; return 1; }
  code=$(echo "$plan" | sed -n 's/^Confirmation code: //p')
  $V promote --name "$RIG-$1" --confirm "$code" --peer-fenced TEST-ROUTING --accept-data-loss 2>&1
}

# ---------------------------------------------------------------- HAProxy
# These use HAPROXY, HP (check port), WP and RP (write and read port) of the part below.

# answers TEXT PATH a|b|none|both: what the two `serve` processes tell a balancer
answers() {
  local t
  t=$($B answers 40 "$2" "$3" "$ADDR_A:$HP" "$ADDR_B:$HP") && ok "$1 (after $t ms)" || bad "$1: $t"
}
# ends TEXT write|read RESULT: how a new connection through HAProxy ends, for 3 s in a row
ends() {
  local t port=$WP
  [ -n "$HAPROXY" ] || return 0
  [ "$2" = write ] || port=$RP
  t=$($B until 40 "$2" "$3" "$port") && ok "$1 (after $t ms)" || bad "$1: $t"
}
# moves TEXT SINCE OLD NEW: the same move as seen by a client that connects again all the time
moves() {
  local t
  [ -n "$HAPROXY" ] || return 0
  t=$($B moved "$WORK/clients.log" "$2" "$3" "$4") && ok "$1, counted from the start of the command: $t" || bad "$1: $t"
}
# hold NAME: a session on the write port that stays open and writes twice a second
hold() {
  [ -n "$HAPROXY" ] || return 0
  $B hold "$WP" "$WORK/hold-$1.log" & JOBS="$JOBS $!"
  $B event "$WORK/hold-$1.log" 0 "write OK" 10 >/dev/null || bad "open a session: $(cat "$WORK/hold-$1.log")"
}
# closed TEXT NAME SINCE
closed() {
  local t
  [ -n "$HAPROXY" ] || return 0
  t=$($B event "$WORK/hold-$2.log" "$3" closed 30) && ok "$1 ($t ms after the start of the command)" || bad "$1: $t"
}
haproxy_logs() {
  show "$WORK/haproxy.log" haproxy
  show "$WORK/serve-a.log" "serve A"; show "$WORK/serve-b.log" "serve B"
  [ ! -s "$WORK/clients.log" ] || awk '$3 != last { print; last = $3 }' "$WORK/clients.log" | tail -20 | sed 's/^/  | new writes, start end result: /'
}

part_haproxy() {
  local t0 t out before=$FAIL cfg=$WORK/haproxy.cfg
  HAPROXY=$(command -v haproxy || true)
  HP=$(free_port); WP=$(free_port); RP=$(free_port)
  echo "== haproxy: the write and the read port through a switch, a stop, a promote and two primaries"
  if [ -n "$HAPROXY" ]; then
    $HAPROXY -v | head -1 | sed 's/^/  | /'
    out=$($HAPROXY -c -f $EX/haproxy.cfg 2>&1) && ok "haproxy -c accepts the file as shipped" || bad "haproxy -c on the shipped file"
    [ -z "$out" ] || echo "$out" | sed 's/^/  | /'
  else
    echo "  haproxy is not installed here. Only the answers it would act on are checked."
  fi
  out=$($B fill $EX/haproxy.cfg "$cfg" "192.0.2.11:6379=>$ADDR_A:$PA*2" "192.0.2.12:6379=>$ADDR_B:$PB*2" \
    "check port 8009 =>check port $HP *2" "bind 127.0.0.1:6379=>bind 127.0.0.1:$WP*1" "bind 127.0.0.1:6380=>bind 127.0.0.1:$RP*1") ||
    { bad "fill in the example: $out"; return 1; }
  diff $EX/haproxy.cfg "$cfg" | sed -n 's/^> */  | replaced: /p'
  pair_up || return 1
  serve_up a; serve_up b
  answers "/primary: A is offered for writes" /primary a
  answers "/replica: B is offered for reads" /replica b
  if [ -n "$HAPROXY" ]; then
    out=$($HAPROXY -c -f "$cfg" 2>&1) && ok "haproxy -c accepts the file with the addresses of this test" || bad "haproxy -c: $out"
    # -db: stay in the foreground, so that the log and the process belong to this script
    $HAPROXY -db -f "$cfg" > "$WORK/haproxy.log" 2>&1 & JOBS="$JOBS $!"
    ends "HAProxy started: new writes go to A" write a
    ends "HAProxy started: new reads go to B" read b
    [ "$FAIL" = "$before" ] || { haproxy_logs; return 1; }
    $B clients "$WP" "$WORK/clients.log" & JOBS="$JOBS $!"
  fi

  echo "  -- planned switch, A to B"
  hold switch
  t0=$(ms); out=$(Va switch 2>&1) || bad "switch: $out"
  echo "  the command took $(( $(ms) - t0 )) ms"
  answers "/primary: B is offered for writes" /primary b
  answers "/replica: A is offered for reads" /replica a
  ends "new writes go to B" write b
  ends "new reads go to A" read a
  moves "switch" "$t0" a b
  closed "the session that was open to A is closed" switch "$t0"
  [ -z "$HAPROXY" ] || sed 's/^[0-9]* /  | that session: /' "$WORK/hold-switch.log"

  echo "  -- the primary B is stopped, then A is promoted by hand"
  hold stop
  t0=$(ms); $CT stop -t 20 "$RIG-b" >/dev/null || bad "stop B"
  echo "  the stop took $(( $(ms) - t0 )) ms"
  answers "/primary: no server is offered for writes" /primary none
  answers "/replica: no server is offered for reads either, the link of A is down" /replica none
  ends "new writes find no server" write closed
  ends "new reads find no server" read closed
  closed "the session that was open to B is closed" stop "$t0"
  t=$(ms); out=$(promote_side a) || bad "promote A: $out"
  echo "  wait for the lost link, plan and promote took $(( $(ms) - t )) ms"
  answers "/primary: A is offered for writes" /primary a
  ends "new writes go to A" write a
  moves "stop and promote" "$t0" b a

  echo "  -- B comes back as a replica"
  { Vb down && node_up b primary --for-rejoin && Vb rejoin --yes && Vb down && node_up b replica; } > "$WORK/return.out" 2>&1 &&
    wait_healthy || { bad "return of B"; show "$WORK/return.out" "return of B"; haproxy_logs; return 1; }
  answers "/replica: B is offered for reads" /replica b
  ends "new writes stay on A" write a
  ends "new reads go to B" read b

  echo "  -- the link is cut and B is promoted while A still runs: two primaries that cannot see each other"
  linkcut || bad "cut the link"
  t=$($B until 10 read a "$ADDR_A:$PA") && ok "clients still reach A without the link" || bad "this test rig lost the port of A with the link: $t"
  hold split
  out=$(promote_side b) || bad "promote B: $out"
  answers "/primary: both say 200" /primary both
  ends "HAProxy refuses new writes" write closed
  t=$(ms); sleep 10
  if [ -n "$HAPROXY" ]; then
    out=$($B accepted "$WORK/clients.log" "$t") && ok "10 s of new writes: $out" || bad "10 s of new writes: $out"
    # The refusal is for new connections. No server is marked down, so nothing closes this one.
    t=$(tail -1 "$WORK/hold-split.log" | cut -d' ' -f2-)
    [ "$t" = "write OK" ] && ok "the documented limit, a session opened to A before the promotion still writes there" || bad "the session opened before the promotion: $t"
  fi

  echo "  -- the link is back, then A gives up its data"
  t0=$(ms); linkheal || bad "restore the link"
  answers "/primary: they see each other and both say 503" /primary none
  ends "HAProxy has no server for new writes" write closed
  closed "the session that was open to A is closed" split "$t0"
  out=$(Va rejoin --yes 2>&1) || bad "rejoin A: $out"
  wait_healthy || bad "the pair is not healthy after the rejoin"
  answers "/primary: B is offered for writes" /primary b
  ends "back to normal: new writes go to B" write b
  ends "back to normal: new reads go to A" read a
  # The clients overwrite one key all the time. The two nodes are not read at the same instant, so stop them first.
  touch "$WORK/clients.log.stop"; sleep 2
  check "verify says IDENTICAL" Va verify --wait 30
  if [ "$FAIL" = "$before" ]; then show "$WORK/haproxy.log" haproxy; else haproxy_logs; fi
  serve_stop
  # shellcheck disable=SC2086
  end $JOBS
  JOBS=
  rig_down
  [ -n "$HAPROXY" ] || skip_part haproxy "HAProxy itself did not run, because it is not installed. The checks above are about the nodes and serve only."
}

# ---------------------------------------------------------------- keepalived

# says a|b 200|503: the answer of the stand-in for /primary on that side
says() { echo "$2" > "$WORK/role-$1.new" && mv "$WORK/role-$1.new" "$WORK/role-$1"; }
# holder TEXT SINCE a|b|both|none
holder() {
  local t
  t=$($B holder "$WORK/holders.log" "$2" "$3" 40) && ok "$1: $t" || bad "$1: $t"
}
reach() { $SUDO ip netns exec "$1" curl -s -o /dev/null -m 2 "http://$2:8009/"; }
keepalived_logs() {
  local n
  show "$WORK/holders.err" monitor
  for n in a b; do
    # one line for each ARP it sends, which says nothing here
    grep -v 'gratuitous ARP' "$WORK/keepalived-$n.log" > "$WORK/keepalived-$n.short"
    show "$WORK/keepalived-$n.short" "keepalived $n" 80
  done
}

part_keepalived() {
  local n ns src peer out t0 t before=$FAIL missing=''
  echo "== keepalived: one address between two network namespaces"
  [ "$(uname -s)" = Linux ] || { skip_part keepalived "network namespaces need Linux"; return 0; }
  for n in keepalived ip /usr/bin/curl; do command -v $n >/dev/null || missing="$missing $n"; done
  [ -z "$missing" ] || { skip_part keepalived "not installed:$missing"; return 0; }
  [ -z "$SUDO" ] || sudo -n true 2>/dev/null || { skip_part keepalived "needs root or passwordless sudo for the network namespaces"; return 0; }
  $SUDO ip netns add "$RIG-na" || { skip_part keepalived "this system does not let us create a network namespace"; return 0; }
  NS_A=$RIG-na
  $SUDO ip netns add "$RIG-nb" && NS_B=$RIG-nb &&
    $SUDO ip link add eth0 netns "$NS_A" type veth peer name eth0 netns "$NS_B" || { bad "join two namespaces"; return 1; }
  for n in a b; do
    if [ $n = a ]; then ns=$NS_A src=192.0.2.11 peer=192.0.2.12; else ns=$NS_B src=192.0.2.12 peer=192.0.2.11; fi
    $SUDO ip -n "$ns" link set lo up && $SUDO ip -n "$ns" addr add $src/24 dev eth0 && $SUDO ip -n "$ns" link set eth0 up || { bad "addresses of $n"; return 1; }
    # A takes the file as it is. B swaps the two addresses, as the documentation says.
    out=$($B fill $EX/keepalived.conf "$WORK/keepalived-$n.conf" "unicast_src_ip 192.0.2.11=>unicast_src_ip $src*1" "        192.0.2.12=>        $peer*1") ||
      { bad "fill in the example: $out"; return 1; }
    chmod 644 "$WORK/keepalived-$n.conf"
    says $n 503
    # </dev/null: sudo must not take the terminal of whoever runs this
    $SUDO ip netns exec "$ns" python3 -B "$ROOT/test/balancer.py" role 8009 "$WORK/role-$n" > "$WORK/role-$n.log" 2>&1 < /dev/null &
  done
  cmp -s $EX/keepalived.conf "$WORK/keepalived-a.conf" && ok "side A runs the file exactly as shipped" || bad "side A does not run the shipped file"
  diff $EX/keepalived.conf "$WORK/keepalived-b.conf" | sed -n 's/^> */  | replaced on B: /p'
  keepalived --version 2>&1 | head -1 | sed 's/^/  | /'
  for n in a b; do
    if [ $n = a ]; then ns=$NS_A; else ns=$NS_B; fi
    out=$($SUDO ip netns exec "$ns" keepalived -t -f "$WORK/keepalived-$n.conf" 2>&1) && ok "keepalived -t accepts the file on side $n" || bad "keepalived -t on side $n (status $?)"
    [ -z "$out" ] || echo "$out" | sed "s#$WORK#.work#g; s/^/  | /"
  done
  for _ in $(seq 50); do reach "$NS_A" 127.0.0.1 && reach "$NS_B" 127.0.0.1 && break; sleep 0.1; done
  reach "$NS_A" 192.0.2.12 && reach "$NS_B" 192.0.2.11 && ok "the two sides reach each other" || {
    bad "the two sides do not reach each other"
    for n in a b; do show "$WORK/role-$n.log" "role $n"; done
    for ns in "$NS_A" "$NS_B"; do $SUDO ip -n "$ns" addr | sed 's/^/  | /'; done
    return 1
  }
  $SUDO python3 -B "$ROOT/test/balancer.py" holders "$NS_A" "$NS_B" 192.0.2.10 "$WORK/holders.log" > "$WORK/holders.err" 2>&1 < /dev/null &
  for _ in $(seq 50); do [ -s "$WORK/holders.log" ] && break; sleep 0.1; done
  says a 200
  t0=$(ms)
  for n in a b; do
    if [ $n = a ]; then ns=$NS_A; else ns=$NS_B; fi
    # -P: VRRP only. -n -l -D: in the foreground, with a detailed log on the console. -p -r: pid files of this run
    $SUDO ip netns exec "$ns" keepalived -P -n -l -D -f "$WORK/keepalived-$n.conf" -p "$WORK/keepalived-$n.pid" -r "$WORK/vrrp-$n.pid" > "$WORK/keepalived-$n.log" 2>&1 < /dev/null &
  done
  holder "only A answers 200: the address is on A, since the start of keepalived" "$t0" a
  [ "$FAIL" = "$before" ] || { keepalived_logs; return 1; }

  t0=$(ms); says a 503; says b 200
  holder "A answers 503 and B 200: the address is on B" "$t0" b
  t0=$(ms); says a 200; sleep 15
  holder "A answers 200 again for 15 s: the address did not return by itself" "$t0" b
  # The line above also passes if it left and came back. This one does not.
  [ -z "$(awk -v t="$t0" '$1 >= t && $2 != "b"' "$WORK/holders.log")" ] && ok "it was on B all that time" || bad "it left B for a while"
  t0=$(ms); says b 503
  holder "B answers 503: the address is on A" "$t0" a
  t=$(grep -c ' both$' "$WORK/holders.log")
  [ "$t" = 0 ] && ok "never on both sides so far, in $(wc -l < "$WORK/holders.log" | tr -d ' ') samples" || bad "on both sides in $t samples"

  echo "  -- the two sides lose each other while both answer 200"
  says b 200; sleep 6
  # Each side sends to a hardware address that nobody has. Both interfaces keep their carrier, as behind a switch.
  t0=$(ms)
  $SUDO ip -n "$NS_A" neigh replace 192.0.2.12 lladdr 02:00:00:00:00:02 nud permanent dev eth0 &&
    $SUDO ip -n "$NS_B" neigh replace 192.0.2.11 lladdr 02:00:00:00:00:01 nud permanent dev eth0 || bad "cut the link"
  if reach "$NS_A" 192.0.2.12 || reach "$NS_B" 192.0.2.11; then bad "the cut did not work"; else ok "the two sides do not reach each other"; fi
  holder "the documented limit, the address is on both sides" "$t0" both
  t0=$(ms); $SUDO ip -n "$NS_A" neigh del 192.0.2.12 dev eth0; $SUDO ip -n "$NS_B" neigh del 192.0.2.11 dev eth0
  sleep 20
  case $(tail -1 "$WORK/holders.log" | cut -d' ' -f2-) in
    a) holder "the link is back: only A keeps the address" "$t0" a ;;
    *) holder "the link is back: only B keeps the address" "$t0" b ;;
  esac

  echo "  -- recorded, not checked: the cable between the two is pulled while both answer 200"
  $SUDO ip -n "$NS_A" link set eth0 down; sleep 10
  echo "  10 s later the address is on: $(tail -1 "$WORK/holders.log" | cut -d' ' -f2-)"
  $SUDO ip -n "$NS_A" link set eth0 up; sleep 15
  echo "  15 s after it is plugged in again: $(tail -1 "$WORK/holders.log" | cut -d' ' -f2-)"
  touch "$WORK/holders.log.stop"
  if [ "$FAIL" = "$before" ]; then
    for n in a b; do
      grep -iE 'entering|script|error' "$WORK/keepalived-$n.log" | tail -30 | sed "s#$WORK#.work#g; s/^/  | keepalived $n: /"
    done
  else keepalived_logs; fi
  namespaces_remove
  ip netns list 2>/dev/null | grep -q "$RIG" && bad "a namespace is left" || ok "the namespaces are gone"
}

# ---------------------------------------------------------------- systemd

# verify_unit FILE: 0 if systemd-analyze has nothing to say about this unit. The output is left in VERIFY_OUT.
verify_unit() {
  local rc=0 only=''
  # Without this option the exit status is 0 whatever it finds. Older versions do not have it.
  systemd-analyze --help 2>/dev/null | grep -q recursive-errors && only=--recursive-errors=no
  # It wants a runtime directory even where there is no user session.
  # shellcheck disable=SC2086
  VERIFY_OUT=$(XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-$WORK/runtime} systemd-analyze --user $only verify "$1" 2>&1) || rc=$?
  [ "$rc" = 0 ] && ! echo "$VERIFY_OUT" | grep -q "$(basename "$1" .service)"
}
unit_logs() {
  systemctl --user status --no-pager -n 0 "$UNIT" 2>&1 | sed "s#$ROOT#CHECKOUT#g; s/^/  | /"
  journalctl --user --no-pager -o cat -n 40 -u "$UNIT" 2>&1 | sed "s#$ROOT#CHECKOUT#g; s/^/  | journal: /"
}
# unit_answers CODE: wait until the unit answers like this; prints the milliseconds
unit_answers() { $B answer 40 /primary "$1" "$ADDR_A:$HP"; }
main_pid() { systemctl --user show -p MainPID "$UNIT" | cut -d= -f2; }

part_systemd() {
  local t t0 out pid new before=$FAIL
  echo "== systemd: the user unit"
  command -v systemd-analyze >/dev/null 2>&1 || { skip_part systemd "systemd is not installed here"; return 0; }
  systemctl --version | head -1 | sed 's/^/  | /'
  (umask 077; mkdir -p "$WORK/runtime")
  verify_unit "$EX/valkeyduet-serve.service" && ok "systemd-analyze verify accepts the unit as shipped" || bad "systemd-analyze verify: $VERIFY_OUT"
  # The same check has to notice a unit that cannot start, or it says nothing.
  sed 's#/usr/bin/python3#/nonexistent/python3#' $EX/valkeyduet-serve.service > "$WORK/valkeyduet-broken.service"
  verify_unit "$WORK/valkeyduet-broken.service" && bad "systemd-analyze verify did not notice a missing program" || ok "it refuses a copy that starts a missing program"
  if ! out=$(systemctl --user show-environment 2>&1); then
    echo "  skipped: starting the unit needs a systemd user session (loginctl enable-linger, XDG_RUNTIME_DIR). It said: $(echo "$out" | head -1)"
    return 0
  fi

  HP=$(free_port)
  UNIT_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
  mkdir -p "$UNIT_DIR/$RIG-serve.service.d" || { bad "create the unit directory"; return 1; }
  UNIT=$RIG-serve.service
  out=$($B fill $EX/valkeyduet-serve.service "$UNIT_DIR/$UNIT" "%h/valkeyduet/bin/valkeyduet serve=>$ROOT/bin/valkeyduet serve --name $RIG-a*1" "192.0.2.11:8009=>$ADDR_A:$HP*1") ||
    { bad "fill in the example: $out"; return 1; }
  # A machine can have both runtimes. valkeyduet would then choose Podman, whatever this run uses.
  printf '[Service]\nEnvironment=VALKEYDUET_RUNTIME=%s\n' "$CT" > "$UNIT_DIR/$UNIT.d/runtime.conf"
  diff $EX/valkeyduet-serve.service "$UNIT_DIR/$UNIT" | sed -n "s#$ROOT#CHECKOUT#; s/^> */  | replaced: /p"
  out=$(systemctl --user daemon-reload 2>&1 && systemctl --user enable --now "$UNIT" 2>&1) && ok "daemon-reload and enable --now" || { bad "enable --now: $out"; unit_logs; return 1; }
  [ -L "$UNIT_DIR/default.target.wants/$UNIT" ] && ok "it is wanted by default.target" || bad "it is not wanted by default.target"
  t=$(unit_answers 503) && ok "without a node /primary is 503, $t ms after the start" || bad "without a node: $t"
  sleep 5
  systemctl --user is-active --quiet "$UNIT" && ok "it keeps running without a node" || bad "it stopped without a node"
  if pair_up; then
    t=$(unit_answers 200) && ok "the pair is up: /primary is 200 after $t ms, without a restart of the unit" || bad "with a node: $t"
    pid=$(main_pid); new=$pid
    t0=$(ms); systemctl --user kill --signal=SIGKILL "$UNIT"
    for _ in $(seq 100); do
      new=$(main_pid)
      [ "${new:-0}" -gt 1 ] && [ "$new" != "$pid" ] && break
      sleep 0.1
    done
    t=$(unit_answers 200) && [ "$new" != "$pid" ] && ok "killed with SIGKILL: systemd started it again and /primary is 200, $(( $(ms) - t0 )) ms after the kill" || bad "after SIGKILL (process $pid, then ${new:-none}): $t"
  fi
  systemctl --user stop "$UNIT"
  out=$(systemctl --user show -p ActiveState -p Result "$UNIT" | sort | tr '\n' ' ')
  [ "$out" = "ActiveState=inactive Result=success " ] && ok "stop: inactive, no failure recorded" || bad "after stop: $out"
  unit_logs
  [ "$FAIL" = "$before" ] || echo "  a check of this part failed. The lines above are the state and the journal of the unit."
  unit_remove
  [ -e "$UNIT_DIR/$RIG-serve.service" ] || [ -L "$UNIT_DIR/default.target.wants/$RIG-serve.service" ] && bad "the unit is left behind" || ok "the unit is removed"
  rig_down
}

echo "valkeyduet routing: $($CT --version), image $IMG, $(date -u +%FT%TZ)"
env_header
T_RUN=$(ms)
for part in "$@"; do
  "part_$part" || [ "$FAIL" -gt 0 ] || bad "$part ended early"
done
echo "== result: $PASS ok, $FAIL failed, parts skipped:${SKIPPED:- none} ($(( ($(ms) - T_RUN) / 1000 )) s)"
[ "$FAIL" = 0 ] || exit 1
[ -z "$SKIPPED" ] || exit 77
