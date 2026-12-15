#!/usr/bin/env bash
# Only stop a Sentinel. Leave both data servers and their replication link up.
set -uo pipefail

valid_quorum() {
  local mode=$1 answer=$2 primary=$3 ip=$4
  case "$mode" in
    both) [[ $answer = 'OK 2 usable Sentinels. Quorum and failover authorization can be reached' ]] || return 1 ;;
    one) [[ $answer = 'NOQUORUM 1 usable Sentinels. Not enough available Sentinels to reach the majority and authorize a failover' ]] || return 1 ;;
    *) return 1 ;;
  esac
  printf '%s' "$primary" | python3 -c '
import sys
fields = sys.stdin.read().splitlines()
if not fields or len(fields)%2:
    sys.exit(1)
info = dict(zip(fields[::2],fields[1::2]))
expected = {"ip":sys.argv[1], "port":"6379", "flags":"master",
            "num-slaves":"1", "num-other-sentinels":"1", "quorum":"1"}
sys.exit(0 if len(info)*2 == len(fields) and expected.items() <= info.items() else 1)
' "$ip"
}

if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return 0; fi
[[ $# = 0 ]] || exit 2
cd "$(dirname "$0")/.." || exit 2
export VALKEYDUET_IMAGE=docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
export VALKEYDUET_UP_EXTRA=
. test/lib.sh

# One observer in each test container. No additional published ports.
monitor() {
  local name=$1; shift
  $CT exec "${RIG}-$name" sh -c '
    VALKEYCLI_AUTH=$(cat /tmp/demo/sentinel.pw) || exit 2
    export VALKEYCLI_AUTH
    exec valkey-cli --raw -p 26379 "$@"' run "$@"
}

start_monitor() {
  $CT exec -d "${RIG}-$1" valkey-server /tmp/demo/sentinel.conf --sentinel
}

prepare_monitor() {
  local name=$1 ip=$2 reply
  # Supply both random passwords over stdin. The observer can discover
  # peers but has no data or role-management commands.
  reply=$($CT exec -i "${RIG}-$name" sh -eu -c '
    umask 077
    mkdir /tmp/demo
    cd /tmp/demo
    read -r observer
    read -r watcher
    printf "%s\n" "$watcher" >sentinel.pw
    VALKEYCLI_AUTH=$(cat /etc/valkeyduet/admin.pw)
    export VALKEYCLI_AUTH
    printf ">%s" "$observer" | valkey-cli --raw -x ACL SETUSER observer reset on \
      resetchannels "&__sentinel__:hello" +ping +info +subscribe +publish \
      "+client|setname" "+client|setinfo"
    {
      echo "port 26379"
      echo "bind 127.0.0.1 $1"
      echo "requirepass $watcher"
      echo "dir /tmp/demo"
      echo "logfile /tmp/demo/log"
      echo "sentinel announce-ip $1"
      echo "sentinel monitor demo $2 6379 1"
      echo "sentinel auth-user demo observer"
      echo "sentinel auth-pass demo $observer"
      echo "sentinel down-after-milliseconds demo 4000"
    } >sentinel.conf
  ' run "$ip" "$IP_A" <"$WORK/auth") || return 1
  [[ $reply = OK ]] || return 1
  [[ $(q "$name" ACL DRYRUN observer REPLICAOF NO ONE) = "User observer has no permissions to run the 'replicaof' command" ]] || return 1
  [[ $(q "$name" ACL DRYRUN observer FAILOVER) = "User observer has no permissions to run the 'failover' command" ]] || return 1
  start_monitor "$name"
}

wait_quorum() {
  local name=$1 mode=$2 answer primary
  local until=$((SECONDS+45))
  while (( SECONDS < until )); do
    if answer=$(monitor "$name" SENTINEL CKQUORUM demo 2>/dev/null) &&
       primary=$(monitor "$name" SENTINEL PRIMARY demo 2>/dev/null) &&
       valid_quorum "$mode" "$answer" "$primary" "$IP_A"; then
      printf 'Sentinel %s | quorum 1 | %s\n' "$name" "$answer"
      return 0
    fi
    sleep 1
  done
  echo "Sentinel $name did not reach the $mode state" >&2
  return 1
}

check_pair() {
  local key=$1
  [[ $(role a) = master && $(role b) = slave && $(inf b master_link_status) = up ]] || return 1
  [[ $(q a SET "$key" ok) = OK && $(q b SET "$key" forbidden) = "READONLY "* ]] || return 1
  $P until b 30 ok GET "$key" >/dev/null || return 1
  echo "$key | primary A | replica B | SET OK READONLY | GET on B ok"
}

compare_sentinel() {
  env_header
  rig_up || return 1
  image_header
  (umask 077; python3 -c 'import secrets; print(secrets.token_hex(32)); print(secrets.token_hex(32))' >"$WORK/auth") || return 1
  prepare_monitor a "$IP_A" && prepare_monitor b "$IP_B" || return 1
  echo "Observer on both nodes denied REPLICAOF and FAILOVER"
  wait_quorum a both && wait_quorum b both && check_pair before || return 1
  monitor b SHUTDOWN NOSAVE >/dev/null || return 1
  wait_quorum a one && check_pair during || return 1
  start_monitor b || return 1
  wait_quorum a both && wait_quorum b both && check_pair after
}

compare_sentinel || { echo "Sentinel observation failed" >&2; exit 1; }
