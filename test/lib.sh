# Test rig: two Valkey nodes on one container host, each on its own network plus
# a shared "link" network that stands in for the wire between two servers.
# Cutting the link is the partition. The nodes are started with the real
# `valkeyduet up`, so the scenarios exercise the same path an operator uses.
#
# Written for bash 3.2 and BSD tools as well as GNU: no `date +%N`, no
# `timeout`, no `sed -i`, no associative arrays. Clocks come from python3.
# shellcheck shell=bash
if [ -z "${VALKEYDUET_RUNTIME:-}" ]; then
  if command -v podman >/dev/null 2>&1; then VALKEYDUET_RUNTIME=podman; else VALKEYDUET_RUNTIME=docker; fi
fi
CT=$VALKEYDUET_RUNTIME
IMG=${VALKEYDUET_IMAGE:-docker.io/valkey/valkey:9.2}
PA=${VALKEYDUET_TEST_PORT_A:-16379}
PB=${VALKEYDUET_TEST_PORT_B:-26379}
# Three octets of a /24 for the link network. Set another one to run two suites at a time.
LINK_NET=${VALKEYDUET_TEST_NET:-10.94.0}
LINK_SUBNET=$LINK_NET.0/24
# more options for `network create` of the link network
LINK_OPTS=''
IP_A=$LINK_NET.11
IP_B=$LINK_NET.12
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# A fresh name and a private child directory are allocated even if KEEP=1.
WORK=$(python3 "$ROOT/test/sandbox.py" new "$CT" "$$") || exit 2
RIG=${WORK##*/}
readonly RIG WORK
echo "Test run $RIG" >&2
finish_sandbox() {
  if [ "${KEEP:-0}" = 1 ]; then
    echo "Retained $RIG. After this shell exits, run make clean RUN=$RIG" >&2
  else
    python3 "$ROOT/test/sandbox.py" finish "$WORK" "$$"
  fi
}
SERVERS=
# serve_stop: end the `valkeyduet serve` processes a scenario started
# shellcheck disable=SC2086
serve_stop() { [ -z "$SERVERS" ] || kill $SERVERS 2>/dev/null; SERVERS=; }
sandbox_exit() {
  local result=$?
  serve_stop
  finish_sandbox || result=1
  exit "$result"
}
trap sandbox_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Prove that load restores a missing tag without removing any of the
# developer's tags or requiring an empty image cache.
sandbox_image() {
  local tag="localhost/$RIG:offline"
  "$CT" tag "$IMG" "$tag" >/dev/null || return 1
  echo "$tag"
}
V="python3 $ROOT/bin/valkeyduet"
# P is for the scripts that source this file; nothing below uses it.
# shellcheck disable=SC2034
P="python3 $ROOT/test/probe.py"
UP_EXTRA=${VALKEYDUET_UP_EXTRA:-}
export VALKEYDUET_RUNTIME VALKEYDUET_IMAGE=$IMG VALKEYDUET_TEST_RUN=$RIG

# Only what this rig created is ever removed: containers vd-a, vd-b and the helpers named below,
# their two volumes and the three vd- networks.
rig_down() {
  local c
  for c in ${RIG}-a ${RIG}-b ${RIG}-a-restore ${RIG}-wipe ${RIG}-look ${RIG}-try; do $CT rm -f $c >/dev/null 2>&1; done
  $CT volume rm ${RIG}-a-data ${RIG}-b-data >/dev/null 2>&1
  for c in ${RIG}-link ${RIG}-lan-a ${RIG}-lan-b; do $CT network rm $c >/dev/null 2>&1; done
  rm -rf "$WORK/conf-a" "$WORK/conf-b"
  return 0
}

node_opts() { # the options that describe node a|b on the rig
  local n=$1 port ip pip link
  if [ "$n" = a ]; then port=$PA ip=$IP_A pip=$IP_B; else port=$PB ip=$IP_B pip=$IP_A; fi
  # podman and docker spell "this network, this address" differently
  if [ "$CT" = docker ]; then link="name=${RIG}-link,ip=$ip"; else link="${RIG}-link:ip=$ip"; fi
  echo "--name ${RIG}-$n --peer $pip --announce $ip --secret-file $WORK/secret --conf $WORK/conf-$n --data ${RIG}-$n-data --network ${RIG}-lan-$n --network $link --publish 127.0.0.1:$port:6379 $UP_EXTRA"
}
# node_up a|b primary|replica [more options]: the real `valkeyduet up`.
# node_opts prints a list of options, which has to be split into words here.
# shellcheck disable=SC2046
node_up() { local n=$1 r=$2; shift 2; $V up --role "$r" $(node_opts "$n") "$@"; }
Va() { local c=$1; shift; $V "$c" --name ${RIG}-a "$@"; }
Vb() { local c=$1; shift; $V "$c" --name ${RIG}-b "$@"; }

# q NODE COMMAND...: one command as the local admin, through valkey-cli inside the container
q() { local n=$1; shift; $CT exec -i "${RIG}-$n" sh /etc/valkeyduet/cli.sh local "$@" 2>&1; }
# inf NODE FIELD: one field of INFO
inf() { q "$1" info | tr -d '\r' | sed -n "s/^$2://p" | head -1; }
role() { inf "$1" role; }

ms() { python3 -c 'import time; print(int(time.time() * 1000))'; }
# jf FIELD[.FIELD]: read one value from JSON on stdin
jf() { python3 -c 'import json, sys
v = json.load(sys.stdin)
for k in sys.argv[1].split("."):
    v = v.get(k) if isinstance(v, dict) else None
print("" if v is None else v)' "$1"; }

free_port() { python3 -c 'import socket
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
# http_until SECONDS PORT/PATH=CODE...: wait until all of them answer like that; prints the milliseconds it took
http_until() { python3 -c 'import http.client, sys, time
def code(port, path):
    c = http.client.HTTPConnection("127.0.0.1", int(port), timeout=3)
    try:
        c.request("GET", "/" + path)
        return c.getresponse().status
    except OSError:
        return 0
    finally:
        c.close()
t0, want = time.monotonic(), [w.replace("=", "/").split("/") for w in sys.argv[2:]]
while True:
    got = [code(port, path) for port, path, _ in want]
    if got == [int(w[2]) for w in want]:
        print(int((time.monotonic() - t0) * 1000)); sys.exit(0)
    if time.monotonic() - t0 > float(sys.argv[1]):
        print("got", got); sys.exit(1)
    time.sleep(0.05)' "$@"; }
# http_gap SECONDS PORT/PATH: ask every 50 ms; prints how often 200 was interrupted and the longest time without it in ms
http_gap() { python3 -c 'import sys, time, urllib.request
def up():
    try:
        return urllib.request.urlopen("http://127.0.0.1:" + sys.argv[2], timeout=3).getcode() == 200
    except OSError:
        return False
end, was, gaps = time.monotonic() + float(sys.argv[1]), True, []
while time.monotonic() < end:
    now, good = time.monotonic(), up()
    if was and not good:
        since = now
        gaps.append(0)
    if not (was and good):
        gaps[-1] = now - since
    was = good
    time.sleep(0.05)
print(len(gaps), int(max(gaps or [0]) * 1000))' "$@"; }
http_body() { python3 -c 'import sys, urllib.request
print(urllib.request.urlopen("http://127.0.0.1:%s/%s" % tuple(sys.argv[1:]), timeout=3).read().decode())' "$@"; }

# fill NODE COUNT PREFIX: COUNT small keys in one script call
fill() { q "$1" eval "for i = 1, tonumber(ARGV[1]) do redis.call('SET', ARGV[2] .. i, i) end return 1" 0 "$2" "$3" >/dev/null; }

# same_offset [SECONDS]: wait until both nodes report the same replication offset
same_offset() {
  local n=$(( ${1:-30} * 5 ))
  for _ in $(seq $n); do
    [ -n "$(inf a master_repl_offset)" ] && [ "$(inf a master_repl_offset)" = "$(inf b master_repl_offset)" ] && return 0
    sleep 0.2
  done
  return 1
}

wait_healthy() {
  for _ in $(seq 60); do
    Va status >/dev/null 2>&1 && Vb status >/dev/null 2>&1 && return 0
    sleep 0.5
  done
  echo "not healthy:" >&2; Va status >&2; return 1
}

# rig_up: fresh networks, fresh volumes, A primary and B replica. Prints nothing; the start times
# of the two nodes are left in T_UP_A and T_UP_B (ms).
rig_up() {
  local t0
  rig_down; mkdir -p "$WORK"
  # shellcheck disable=SC2086
  $CT network create $LINK_OPTS --subnet $LINK_SUBNET ${RIG}-link >/dev/null || return 1
  $CT network create ${RIG}-lan-a >/dev/null || return 1
  $CT network create ${RIG}-lan-b >/dev/null || return 1
  [ -s "$WORK/secret" ] || (umask 077; $V secret > "$WORK/secret")
  t0=$(ms); node_up a primary > "$WORK/up-a.out" 2>&1 || { cat "$WORK/up-a.out" >&2; return 1; }
  # T_UP_A and T_UP_B are results for the scripts that source this file; nothing here reads them.
  # shellcheck disable=SC2034
  T_UP_A=$(( $(ms) - t0 ))
  t0=$(ms); node_up b replica > "$WORK/up-b.out" 2>&1 || { cat "$WORK/up-b.out" >&2; return 1; }
  # shellcheck disable=SC2034
  T_UP_B=$(( $(ms) - t0 ))
  wait_healthy
}

# The cut takes both nodes off the link network. Taking off only one is not a clean cut on Docker:
# the other one's link address stays reachable through the host's bridges, a retrying replica can get a
# connection through that way while the networks are being rearranged, and such a connection then
# survives every later one-sided cut (seen during development: replica connected from the bridge's
# gateway address, data flowing during the "cut").
linkcut() { $CT network disconnect ${RIG}-link ${RIG}-a && $CT network disconnect ${RIG}-link ${RIG}-b; }
linkheal() { $CT network connect --ip $IP_B ${RIG}-link ${RIG}-b && $CT network connect --ip $IP_A ${RIG}-link ${RIG}-a; }

# resync_kind NODE FULL_BEFORE PARTIAL_BEFORE: what the primary NODE served since those counter values
resync_kind() {
  local f p
  f=$(inf "$1" sync_full); p=$(inf "$1" sync_partial_ok)
  if [ "$f" -gt "$2" ]; then echo "full resync"; elif [ "$p" -gt "$3" ]; then echo "partial resync"; else echo "no resync"; fi
}

rig_clean() { rig_down; }

# What ran where, printed at the top of every run so that a saved log says by itself which versions it measured.
# No host name, no user name, no address: a log is meant to be published as it is.
TOOL_VERSION=$($V --version | sed 's/^valkeyduet //')
env_header() {
  local os cpu mem
  case "$(uname -s)" in
    Linux)  os=$(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME"); cpu=$(nproc 2>/dev/null); mem=$(awk '/^MemTotal:/{print $2 * 1024}' /proc/meminfo 2>/dev/null) ;;
    Darwin) os="macOS $(sw_vers -productVersion 2>/dev/null)"; cpu=$(sysctl -n hw.ncpu 2>/dev/null); mem=$(sysctl -n hw.memsize 2>/dev/null) ;;
  esac
  echo "# tool: valkeyduet $TOOL_VERSION, python $(python3 -c 'import platform; print(platform.python_version())'), bash $BASH_VERSION"
  echo "# host: $(uname -srm), ${os:-unknown OS}, ${cpu:-?} CPUs, ${mem:-?} B memory"
  if [ "$CT" = docker ]; then
    # with Docker Desktop the engine is a Linux VM with its own kernel, CPU count and memory
    echo "# runtime: docker client $($CT version --format '{{.Client.Version}}' 2>/dev/null), engine $($CT version --format '{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}' 2>/dev/null), $($CT info --format '{{.OperatingSystem}}, kernel {{.KernelVersion}}, {{.NCPU}} CPUs, {{.MemTotal}} B memory' 2>/dev/null)"
  else
    echo "# runtime: $($CT --version), rootless $($CT info --format '{{.Host.Security.Rootless}}' 2>/dev/null), $($CT info --format '{{.Host.OCIRuntime.Name}}, network {{.Host.NetworkBackend}}, storage {{.Store.GraphDriverName}}' 2>/dev/null)"
  fi
  # other load decides how far a timing can be trusted; the count says nothing about what they did
  echo "# other containers running on this runtime when the run started: $($CT ps -q 2>/dev/null | wc -l | tr -d ' ')"
}
# After the rig is up, so that the image is there even where `up` had to pull it first.
image_header() {
  local id
  id=$($CT image inspect --format '{{.Id}}' "$IMG" 2>/dev/null)
  echo "# image: $IMG, id sha256:${id#sha256:}, $($CT image inspect --format '{{.Os}}/{{.Architecture}}' "$IMG" 2>/dev/null), digest $($CT image inspect --format '{{range .RepoDigests}}{{.}} {{end}}' "$IMG" 2>/dev/null | sed 's/ $//; s/^$/none (image was loaded, not pulled)/')"
  echo "# server: A Valkey $(inf a valkey_version), B Valkey $(inf b valkey_version), build $(inf a redis_build_id), as the container sees its system: $(inf a os)"
}

PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "  ok    $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL  $*"; }
# check TEXT COMMAND...: the command has to succeed. If it fails, the end of its output is shown.
check() {
  local d=$1; shift
  if "$@" > "$WORK/check.out" 2>&1; then ok "$d"; else bad "$d"; tail -n 8 "$WORK/check.out" | sed 's/^/  | /'; fi
}

# An early return or a scenario with no checks must not silently pass.
run_scenario() {
  local before_pass=$PASS before_fail=$FAIL scenario_rc=0 scenario_skipped=0
  "$1" || scenario_rc=$?
  [ "$FAIL" = "$before_fail" ] || return 0
  if [ "$scenario_rc" != 0 ]; then
    bad "$1 returned $scenario_rc before completing"
  elif [ "$PASS" = "$before_pass" ] && [ "$scenario_skipped" = 0 ]; then
    bad "$1 produced no checks"
  fi
}
skip_scenario() { scenario_skipped=1; echo "  skipped: $*"; }
