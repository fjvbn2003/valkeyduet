#!/usr/bin/env bash
# Healthy pair only. The direct detach creates two writers on purpose.
# All four arms use separate throwaway containers and random secrets.
set -uo pipefail

validate_outcome() {
  local policy=$1 before=$2 action=$3 final=$4 a=$5 b=$6 left=$7 right=$8 state=$9
  [[ $before = "master slave up" ]] || return 1
  case "$policy" in
    failover|switch)
      [[ $action = OK && $final = "slave master up" && $a = "READONLY "* && $b = OK &&
         $left = B && $right = B && $state = healthy ]] ;;
    plan)
      [[ $action = live_link && $final = "$before" && $a = OK && $b = "READONLY "* &&
         $left = A && $right = A && $state = healthy ]] ;;
    detach)
      [[ $action = OK && $final = "master master none" && $a = OK && $b = OK &&
         $left = A && $right = B && $state = split_brain ]] ;;
    *) return 1 ;;
  esac
}

# Allow the offline tests to exercise the checks without starting a runtime.
if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return 0; fi
cd "$(dirname "$0")/.." || exit 2
if [[ $# = 0 ]]; then
  for mode in failover switch plan detach; do
    bash test/compare-roles.sh "$mode" || exit 1
  done
  exit 0
fi
[[ $# = 1 ]] || exit 2
case $1 in failover|switch|plan|detach);; *) exit 2;; esac
export VALKEYDUET_IMAGE=docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
export VALKEYDUET_UP_EXTRA=
. test/lib.sh

observe_roles() {
  local a b link
  a=$(role a) && b=$(role b) || return 1
  case "$a $b" in
    "master slave") link=$(inf b master_link_status) || return 1 ;;
    "slave master") link=$(inf a master_link_status) || return 1 ;;
    "master master") link=none ;;
    *) return 1 ;;
  esac
  printf '%s %s %s\n' "$a" "$b" "$link"
}

check_health() {
  local report status=0
  report=$(Va check --json) || status=$?
  echo "$report" | python3 -c '
import json, sys
check = json.load(sys.stdin)
if len(check["nodes"]) == 2 and all(check["nodes"].values()):
    if sys.argv[1] == "0" and check["healthy"] is True and not check["reasons"]:
        print("healthy")
        sys.exit(0)
    if sys.argv[1] == "1" and check["healthy"] is False and "split_brain" in check["reasons"]:
        print("split_brain")
        sys.exit(0)
sys.exit(1)
' "$status"
}

compare_roles() {
  local policy=$1 before action=OK final a b left right state refusal status=0 expected
  env_header
  rig_up || return 1
  image_header
  [[ $(q a set order base) = OK ]] || return 1
  $P until b 30 base get order >/dev/null || return 1
  before=$(observe_roles) || return 1
  [[ $before = "master slave up" && $(check_health) = healthy ]] || return 1
  case "$policy" in
    failover)
      action=$(q a FAILOVER TO "$IP_B" 6379 TIMEOUT 10000) || return 1
      expected="slave master up" ;;
    switch)
      Va switch || return 1
      expected="slave master up" ;;
    plan)
      refusal=$(Vb promote --plan 2>&1) || status=$?
      [[ $status = 1 && $refusal = *"replication must be disconnected"* ]] || return 1
      action=live_link
      expected="$before" ;;
    detach)
      action=$(q b REPLICAOF NO ONE) || return 1
      expected="master master none" ;;
  esac
  for _ in $(seq 60); do
    final=$(observe_roles) && [[ $final = "$expected" ]] && break
    sleep 0.2
  done
  [[ $final = "$expected" ]] || return 1
  a=$(q a SET order A) || return 1
  b=$(q b SET order B) || return 1
  case "$policy" in
    failover|switch) $P until a 30 B get order >/dev/null || return 1 ;;
    plan) $P until b 30 A get order >/dev/null || return 1 ;;
  esac
  left=$(q a GET order) && right=$(q b GET order) || return 1
  state=$(check_health) || return 1
  [[ $(observe_roles) = "$final" ]] || return 1
  validate_outcome "$policy" "$before" "$action" "$final" "$a" "$b" "$left" "$right" "$state" || return 1
  echo "$policy $action | $final | SET ${a%% *} ${b%% *} | GET $left $right | $state"
}

compare_roles "$1" || { echo "Could not confirm the $1 outcome" >&2; exit 1; }
