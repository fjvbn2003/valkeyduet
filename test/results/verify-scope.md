# When the payloads match but recovery state differs

[Runbook](../../docs/operations.md) · [Comparison design](../../docs/design.md#verify) · [한국어](#한국어)

2026-12-15 UTC · Rocky Linux 9.8 x86_64 · rootless Podman 5.8.2 ·
Valkey 9.2.2 · CLI SHA-256 `0bdc5eb0fd867413fdd2addfcf633ddc17430428cb87c8ac5d025ffebfd4b337`.

We ran [t01 and t14](../scenarios.sh) on a disposable pair on one host.
The two scenarios passed 24 checks. In t01 the CLI compared 200,001 keys
in 2,559 ms in one pass. This is a small synthetic workload. Measure the
impact of long scripts and large keys on your own latency budget.

## Changes made only on the replica

| Test | Exit | Observation |
| --- | --- | --- |
| Two empty copies, `--min-keys 1` | 2 | Insufficient coverage |
| 260 hash fields and 24 pending messages, aligned copies | 0 | Both keys match |
| Add expiry to field 258 | 1 | One different key in the summary, no key names |
| Same expiry difference with `--ignore-ttl` | 0 | The exception covers field expiry too |
| Acknowledge only entry 24 on B | 1 | The payloads still match |
| Acknowledge the same entry on A and wait | 0 | The pending lists agree again |
| Add a consumer with nothing pending | 1 | Consumer membership differs |
| Add an empty group | 1 | Group membership differs |
| Advance the last generated stream ID | 1 | Future stream IDs can differ |

## Reproduce

Run `VALKEYDUET_RUNTIME=podman test/scenarios.sh t01 t14` on an isolated
test host. Scenario t14 deliberately makes a test replica writable to
introduce each change. Never do this to a live replica.

[HPEXPIRETIME](https://valkey.io/commands/hpexpiretime/) reads absolute
expiry deadlines. [XINFO STREAM FULL](https://valkey.io/commands/xinfo-stream/)
with an unlimited count includes entries beyond the first page. Delivery
clocks and idle times are excluded. Separate scans can miss concurrent
changes. Pause writers for acceptance and check the independent business
record before any [manual recovery](manual-recovery.md).

## 한국어

Rocky Linux 한 대의 Valkey 9.2.2 노드 두 개에서 t01, t14를 실행해
검사 24개가 통과했습니다. 한 번의 전체 대조에서 키 200,001개에
2,559ms가 걸렸습니다. 운영 지연의 상한으로 쓰지 마세요.

해시 필드 260개 중 258번째의 만료 시각만 바꾼 경우와, 메시지 본문은
같지만 24번째 메시지를 B에서만 처리 완료한 경우를 구별했습니다.
만료 시각을 무시하는 옵션은 해시 필드 만료에도 적용됩니다. 두 노드가
모두 비었을 때 한 개 이상의 키를 요구하면 종료값 2로 중단됩니다.

이 시험은 격리된 복제본을 일부러 수정합니다. 운영 중인 복제본에서
실행하지 마세요. [운영 안내](../../docs/operations.ko.md)에 따라
쓰기와 소비자 처리를 멈추고, 별도 업무 기록과 대조한 뒤 판단하세요.
