# Does an acknowledged write reach the replica?

[Observations and source hashes](acknowledgements.json) · [Scenario t03](../scenarios.sh) · [한국어](#한국어)

We used the same Valkey client on A and an independent read on B. A
client issued numbered SETs with a 5 ms pause and recorded successful
replies. We disconnected the replica after three seconds, then killed
the primary. We read the acknowledged keys on B before any promotion.
Every run had two freshly created containers on one Docker host.

The fractions below count **missing acknowledged keys / acknowledged
writes**. Each row describes three separate fault injections.

| System | Valkey | SET, 2 s | SET + WAIT, 2 s | Unconfirmed | Require replica, 15 s | Refused |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| macOS 26.5.2 | 9.2.2 | 293 / 692 | 0 / 359 | 10 | 1,338 / 1,672 | 594 |
| Ubuntu 24.04.5 | 9.2.2 | 417 / 957 | 0 / 521 | 11 | 2,004 / 2,546 | 806 |

- With an ordinary SET the local OK was enough for the receipt.
- With `WAIT 1 100` the same connection had to report at least one
  replica acknowledgement. An unconfirmed write could still have taken
  effect. Keep a unique request ID and reconcile before retrying.
- `--require-replica` asks Valkey to refuse writes after the configured
  lag bound. We cut the link for 15 seconds to cross its ten-second
  threshold. Its totals cannot be compared directly to the two-second
  tests. Successful writes were still missing during the grace period.

Run `test/scenarios.sh t03` in a disposable environment. These trials
measure different [client acknowledgement](https://valkey.io/commands/wait/)
and [server policies](https://valkey.io/topics/replication/) using Valkey
itself. Sentinel was absent from the write-loss tests. No sample guarantees zero loss, disk
persistence or future availability. valkeyduet keeps promotion manual.
Keep clients isolated until the old writer is fenced and the loss
decision has been approved.

## Does a healthy link prevent loss?

For two further t03 runs per host, we left replication connected until
SIGKILL and sent 100,000-byte values in batches of 50. The second Ubuntu
run lost **3 of 2,900 acknowledged keys**. An [earlier Ubuntu
run](https://github.com/fjvbn2003/valkeyduet/blob/f36d59b4b10acf3c9afdd6869ef35bf2e8fd3156/test/results/acknowledgements.md)
lost 9 of 3,100. Timing matters. A run with zero missing keys cannot
rule out loss.

The last two columns come from a different scenario, t02, with six
planned switches during a single load. Every acknowledged key was on the
new primary. Some requests still received errors. The client counted
successful calls separately and checked key presence. It did not compare
the payloads or force both disks to flush.

| Host | Missing / acknowledged, two connected stops | Six switches, all keys found | Client errors |
| --- | --- | ---: | ---: |
| macOS 26.5.2 | 0 / 1,826, 0 / 1,866 | 39,067 | 6 |
| Ubuntu 24.04.5 | 0 / 2,800, 3 / 2,900 | 239,056 | 6 |

[All trials](acknowledgements.json) include the single-write, pipelined
and WAIT controls. Keep both histories and the client journal. Check IDs
and payload digests as well as the [recovery metadata](verify-scope.md)
before allowing a new writer to serve traffic.

## 한국어

A에서 3초간 쓴 뒤 복제망을 끊고 주 서버를 강제 종료했습니다. 승격 전에
B에 남은 키와 클라이언트 기록을 비교했습니다. 표의 분수는 **복제본에서
빠진 성공 건수 / 성공으로 기록한 건수**입니다. 앞의 두 시험에서는
단절 2초 뒤에 종료했습니다. `WAIT 1 100`은 같은 연결에서 복제본 한 대의
응답까지 받은 경우만 성공으로 셌습니다. 미확인 건은 실행됐을 수 있으니
재시도 전에 업무 식별자로 확인하세요.

`--require-replica`는 지연이 제한을 넘으면 서버가 쓰기를 거절하는 기능입니다.
10초 제한이 적용될 때까지 관찰하려고 단절 시간을 15초로 늘렸습니다.
앞의 두 수치와 총량을 직접 비교할 수 없습니다. 이 시험에서도 제한이 걸리기
전에 성공한 쓰기가 유실됐습니다. 쓰기 유실 시험 중에는 Sentinel을 사용하지 않았습니다.
수동 승격과 복제본 응답 확인을 함께 사용해도 무손실이 보장되지는 않습니다.

망을 끊지 않고 100,000바이트 값을 50개씩 보낸 뒤 주 서버만 강제 종료한
실험도 있습니다. Ubuntu의 두 번째 실행에서는 성공 2,900건 중 3건이
빠졌고 이전 기록에서는 3,100건 중 9건이 빠졌습니다. 별도 부하에서
여섯 번의 계획 전환을 한 경우에는 승인된 키가 모두 남았지만 일부 요청은
오류를 받았습니다. 이 실험에서는 키의 존재만 확인했습니다. 복구할 때는
양쪽 원본을 보존해 본문과 클라이언트의 성공 응답 기록도 대조하세요.

## Who can write after a manual command?

[Four role tests and one Sentinel check per run](roles.json) · [Disposable fixture](../compare-roles.sh) · [한국어](#수동-명령-후-어느-쪽에서-쓸-수-있을까요)

We started **four fresh pairs in sequence**. Each time A was primary,
B followed A, and the same base value was present on both. We checked
both roles and the replication link, issued one manual command, waited
for the final roles and wrote `A` on A followed by `B` on B to the same
key. We waited for replication where applicable and read both servers.

| Action on a healthy pair | Write on A | Write on B | Values read A / B | Health probe |
| --- | --- | --- | --- | --- |
| Native `FAILOVER TO` B on A | READONLY | OK | B / B | Healthy |
| `valkeyduet switch` on A | READONLY | OK | B / B | Healthy |
| `valkeyduet promote --plan` on B, refused | OK | READONLY | A / A | Healthy |
| Native `REPLICAOF NO ONE` on B, intentional misuse | OK | OK | A / B | Two primaries |

The [native handoff](https://valkey.io/commands/failover/) already
coordinates the two roles. It runs asynchronously. Verify completion
before moving clients. `switch` uses that command and also checks the
target, saves both roles, waits for reconnection and checks the identity
of the new primary. If you already manage these steps, the native
procedure can be enough.

[Detaching B](https://valkey.io/commands/replicaof/) is a different
operation. It leaves A writable. In this fixture A was still serving
and the plan step correctly refused to begin emergency recovery. Neither
a CLI nor a timeout can establish a physical fence. Limit administrative
access, stop old writers independently and follow the
[recovery procedure](../../docs/recovery.md). We did not run Sentinel or
measure client rerouting, restart durability or data loss in these four
trials. The interrupted write tests above are separate.

Run `VALKEYDUET_RUNTIME=docker make compare` or
`VALKEYDUET_RUNTIME=podman make compare` on a disposable host with
Python 3.9 or newer. The fixture pulls a pinned Valkey 9.2.2 image if
necessary, allocates a fresh network and volumes per trial, and exercises
the actual admin commands. Keep this separate from the scenario suite
because the network range and loopback ports overlap. Do not reproduce
the detach on live servers.

## 수동 명령 후 어느 쪽에서 쓸 수 있을까요?

처음에는 A가 쓰기 서버이고 B가 복제본인 정상 상태였습니다. 매번 새로
구성한 두 대에서 수동 명령을 하나만 실행하고 역할을 확인했습니다.
같은 키에 A에서 `A`를, B에서 `B`를 차례로 쓴 뒤 양쪽 값을 읽었습니다.

| 정상 상태에서 실행한 명령 | A 쓰기 | B 쓰기 | 최종 값 A / B |
| --- | --- | --- | --- |
| A에서 기본 `FAILOVER TO` B | 거부 | 성공 | B / B |
| A에서 `valkeyduet switch` | 거부 | 성공 | B / B |
| B에서 `valkeyduet promote --plan` 실행 거부 | 성공 | 거부 | A / A |
| A를 격리하지 않고 B에서 `REPLICAOF NO ONE` 실행 | 성공 | 성공 | A / B |

기본 `FAILOVER`로도 계획된 전환을 할 수 있습니다. 응답이 돌아온 뒤에
실제 전환을 확인하세요. `switch`도 이 명령을 사용합니다. 대상 확인, 역할
저장, 복제 연결과 새 주 서버 확인까지 포함합니다. 운영 절차에서 이미
처리하고 있다면 기본 기능으로 충분할 수 있습니다.

B를 직접 분리하면 A는 쓰기를 계속 받습니다. 이 시험에서는 두 서버의 값이
갈렸고 상태 검사가 이를 감지했습니다. `promote --plan`은 살아 있는 복제
연결을 보고 중단했지만 이 검사가 이전 서버를 실제로 격리해 주지는 않습니다.
이 네 가지 명령 시험에서는 Sentinel과 클라이언트 전환을 제외했습니다. 위의 쓰기 유실 실험과
별개입니다. 폐기 가능한 환경에서만 `VALKEYDUET_RUNTIME=docker make compare`
또는 `VALKEYDUET_RUNTIME=podman make compare`로 재현하세요.

## Can one Sentinel authorize a failover?

[Measurements and source hashes](roles.json) · [Run the fifth trial](../compare-sentinel.sh) · [한국어](#sentinel-하나만으로-승인할-수-있나요)

We started one [Valkey Sentinel](https://valkey.io/topics/sentinel/) in
each disposable Valkey 9.2.2 container. The primary stayed on A. The
replica stayed connected on B. Both Sentinels had discovered each other
and monitored A with quorum **1**. We stopped only the Sentinel on B,
then brought that process back on the same configuration.

| Sentinel processes | `SENTINEL CKQUORUM demo` on A | SET on A / B | B read A's new value |
| --- | --- | --- | --- |
| Both running | OK, 2 usable | OK / READONLY | Yes |
| B stopped | NOQUORUM, 1 usable, insufficient majority | OK / READONLY | Yes |
| Both running again | OK, 2 usable | OK / READONLY | Yes |

Each phase used a new key. The test checked A's address, one known
replica, one other known Sentinel, quorum 1 and a healthy primary before
accepting the response. Both monitors returned OK at the start and end.
Docker on macOS arm64 and Ubuntu amd64 and rootless Podman on two Rocky
Linux amd64 machines all gave the same outcome. Each trial used a fresh
pair on one host.

Quorum 1 permits one report to establish failure. Election authorization
still requires a majority of the two known Sentinels. Reducing the
detection threshold cannot change that requirement. A healthy data pair
can therefore keep working while the monitors lack the votes for an
election.

We tested membership and voting readiness only. The temporary observer
accounts could discover peers but had no authority to change replication.
We verified this on both data servers with `ACL DRYRUN`. A successful
`CKQUORUM` does not prove permission to perform a role change or the
safety of a failover. We never requested an election. valkeyduet itself
does not install Sentinel.

Run `VALKEYDUET_RUNTIME=docker test/compare-sentinel.sh` on an isolated
test machine. Set the runtime to `podman` for rootless Podman. `make compare` runs this after the four role tests.

## Sentinel 하나만으로 승인할 수 있나요?

두 서버에서 Sentinel을 각각 하나씩 실행해 서로를 발견할 때까지 기다렸습니다.
장애 감지에 필요한 수는 1이었습니다. 두 데이터 서버를 살려 둔 채 B의
Sentinel만 멈췄습니다. A에서 `SENTINEL CKQUORUM demo`를 실행하니
사용 가능한 감시자가 2개일 때는 성공했고 1개만 남으면 과반을 충족하지
못해 `NOQUORUM`이 나왔습니다. 같은 설정으로 B의 감시자를 다시 시작하자
두 감시자 모두 성공했습니다.

각 단계에서 서로 다른 키를 썼습니다. A에서 성공한 쓰기는 B에서 읽을 수
있었고 B에 직접 쓰면 거부됐습니다. A가 계속 주 서버였으며 B는 연결된
복제본이었습니다. 감시 프로세스의 선출 준비 상태와 실제 쓰기 가능 여부는
따로 확인해야 합니다.

이 실험에서는 감시자 계정에 복제 역할 변경 권한을 부여하지 않았으며
양쪽에서 `ACL DRYRUN`으로 거부를 확인했습니다. 선출이나 자동 승격을
실행하지 않았습니다. `CKQUORUM`은 필요한 표를 확보할 수 있는지 점검하며
권한, 데이터 보존, 안전한 전환을 보장하지 않습니다. valkeyduet은
Sentinel을 설치하지 않습니다.
