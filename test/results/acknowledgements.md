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
itself. We did not run Sentinel. No sample guarantees zero loss, disk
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
전에 성공한 쓰기가 유실됐습니다. Sentinel은 실행하지 않았습니다.
수동 승격과 복제본 응답 확인을 함께 사용해도 무손실이 보장되지는 않습니다.

망을 끊지 않고 100,000바이트 값을 50개씩 보낸 뒤 주 서버만 강제 종료한
실험도 있습니다. Ubuntu의 두 번째 실행에서는 성공 2,900건 중 3건이
빠졌고 이전 기록에서는 3,100건 중 9건이 빠졌습니다. 별도 부하에서
여섯 번의 계획 전환을 한 경우에는 승인된 키가 모두 남았지만 일부 요청은
오류를 받았습니다. 이 실험에서는 키의 존재만 확인했습니다. 복구할 때는
양쪽 원본을 보존해 본문과 클라이언트의 성공 응답 기록도 대조하세요.
