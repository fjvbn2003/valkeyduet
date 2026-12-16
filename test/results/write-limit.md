# How many writes can still succeed after the link breaks?

[한국어](#한국어) · [Reply times and source digests](write-limit.json) · [Check the numbers](../test_write_limit.py) · [Recovery procedure](../../docs/recovery.md)

With `--require-replica --max-lag 1`, A still accepted **9, 10 and 10 writes**
before the first refusal. All three first refusals arrived more than two
seconds after the cut. B still held only the key written before the cut.

**Keep B read-only.** Before redirecting traffic, isolate A and compare
the actual values with an independent list of accepted writes. If you
cannot account for an operation, keep writes paused. The lag setting
cannot tell you how many writes B has received.

## Three separate cuts per setting

Each column lists trials a, b, c in the same order. Times include the
client, remote command and reply. The timer started after the network
rule took effect. A single client issued one `SET NX` at a time.

| Max lag (s) | Successful writes on A | First `NOREPLICAS` reply (ms) |
| ---: | ---: | ---: |
| 1 | 9, 10, 10 | 2125, 2198, 2171 |
| 2 | 14, 15, 9 | 3216, 3162, 2112 |
| 5 | 27, 29, 29 | 6408, 6159, 6158 |
| 10 | 53, 54, 56 | 11167, 11373, 11361 |

A stayed up throughout the interruption. After reconnection, **all 315**
successful writes across the twelve trials reached B without a retry.
A faster client could fit many more requests into the same interval.
These observations cannot bound lost writes if A never comes back.
See the [separate stop tests](acknowledgements.md) for that case.

## What we checked

On 2026-12-15 UTC we ran the [RC1 client](https://github.com/fjvbn2003/valkeyduet/tree/49603164562df1a22ace9bb188bbe26217671e5a)
on two KubeVirt VMs on separate hosts. Both ran Rocky Linux 9.8 with
SELinux enforcing, rootless Podman 5.8.2 and a WireGuard link. The
[record](write-limit.json) identifies the engine image, client and
[offline kit](https://github.com/fjvbn2003/duet-lab/releases/tag/v0.1.0-rc.1).

1. Check A is primary, B is a replica and both use `min-replicas-to-write 1`
   and the selected `min-replicas-max-lag`. Confirm one baseline key on both.
2. Interrupt replication on the test pair. Give each request a unique
   key and value. Record every reply until five consecutive refusals.
3. Compare the complete key lists and values against the request log.
   Check that B rejects writes and both processes retain their roles.
4. Restore the link. Read both copies and confirm one more key. The final
   count in `payloads_both` includes both the baseline and final key.

The two boundary writes used [WAIT](https://valkey.io/commands/wait/)
and [WAITAOF](https://valkey.io/commands/waitaof/) on the same connection
as the write. The timed writes used `SET NX` alone.
[Valkey replication](https://valkey.io/topics/replication/) explains
what each acknowledgement establishes.

From the repository root, check the tables offline with Python 3.9+.

```sh
python3 -B test/test_write_limit.py
```

To observe a refusal on a disposable container host, follow the
[integration setup](../../CONTRIBUTING.md) and run `make test T=t06`.
That one-host scenario uses a different load and starts its timer
before interrupting traffic. Expect different timings.

## 한국어

`--require-replica --max-lag 1`로 설정해도 A는 처음 쓰기를 거부하기 전에
**9건, 10건, 10건**을 더 받았습니다. 세 번 모두 회선이 끊기고 2초가 지난 뒤에
첫 거부 응답이 왔습니다. 그동안 B에는 단절 전에 쓴 키 하나만 있었습니다.

**B는 읽기 전용으로 유지하세요.** 쓰기 경로를 바꾸기 전에 A를 격리하고,
성공한 요청을 따로 기록한 목록과 실제 값을 대조하세요. 확인할 수 없는 요청이
있다면 쓰기 전환을 보류합니다. 지연 설정으로는 B가 받은 쓰기 수를 알 수 없습니다.

### 설정마다 세 번씩 연결을 끊은 결과

각 칸은 시험 a, b, c 순서입니다. 통신 차단 규칙 적용이 끝난 시점부터 응답을
받을 때까지 측정했습니다. 클라이언트와 원격 명령 실행 시간도 포함됩니다.
클라이언트 하나가 `SET NX`의 응답을 받은 뒤 다음 요청을 보냈습니다.

| 최대 지연(초) | A에서 성공한 쓰기(건) | 첫 `NOREPLICAS` 응답까지(ms) |
| ---: | ---: | ---: |
| 1 | 9, 10, 10 | 2125, 2198, 2171 |
| 2 | 14, 15, 9 | 3216, 3162, 2112 |
| 5 | 27, 29, 29 | 6408, 6159, 6158 |
| 10 | 53, 54, 56 | 11167, 11373, 11361 |

A는 계속 실행 중이었습니다. 연결을 복구하자 12회 시험에서 성공한 **315건 모두**
재전송 없이 B에 도착했습니다. 더 빠른 클라이언트는 같은 시간에 더 많은 요청을
보낼 수 있습니다. A가 복구되지 않을 때의 손실 상한은 이 수치에서 구할 수 없습니다.
그 경우에는 [별도의 중단 시험](acknowledgements.md#한국어)을 참고하세요.

### 확인 방법

2026년 12월 15일 UTC, 서로 다른 호스트에서 KubeVirt VM 두 대에
[RC1에 포함된 클라이언트](https://github.com/fjvbn2003/valkeyduet/tree/49603164562df1a22ace9bb188bbe26217671e5a)를 설치했습니다.
두 VM은 Rocky Linux 9.8에서 SELinux 강제 모드와 rootless Podman 5.8.2를 사용했고,
WireGuard로 연결했습니다. 엔진 이미지와 클라이언트, [배포본](https://github.com/fjvbn2003/duet-lab/releases/tag/v0.1.0-rc.1)의
검증값은 [시험 기록](write-limit.json)에 있습니다.

1. A가 주 노드, B가 복제본인지 확인합니다. 양쪽의 `min-replicas-to-write 1`과
   설정한 `min-replicas-max-lag`를 확인하고 첫 키를 양쪽에서 읽습니다.
2. 시험 노드 사이의 복제 연결을 끊습니다. 새 키와 값을 매번 사용하고 연속으로
   다섯 번 거부될 때까지 응답을 모두 기록합니다.
3. 전체 키 목록과 값을 요청 기록에 대조합니다. B가 쓰기를 거부하는지,
   두 프로세스와 역할이 그대로인지 확인합니다.
4. 연결을 복구하고 양쪽에서 다시 읽습니다. 마지막 키를 하나 더 쓰고 확인합니다.
   `payloads_both`에는 단절 전후에 따로 쓴 두 키도 포함됩니다.

단절 전후에 쓴 두 키는 쓰기와 같은 연결에서 [WAIT](https://valkey.io/commands/wait/)와
[WAITAOF](https://valkey.io/commands/waitaof/)로 확인했습니다. 시간을 잰 구간에는
`SET NX`만 사용했습니다. 응답별 보장 범위는 [Valkey 복제 문서](https://valkey.io/topics/replication/)에서 확인하세요.

표의 숫자를 검산하려면 저장소 최상위 폴더에서 Python 3.9 이상으로 실행하세요.
서버는 필요하지 않습니다.

```sh
python3 -B test/test_write_limit.py
```

실제 거부 동작을 보려면 [통합 시험 준비](../../CONTRIBUTING.ko.md)를 마치고
일회용 컨테이너 호스트에서 `make test T=t06`을 실행하세요. 이 시험은 한 호스트에서
다른 부하를 사용하며 통신을 끊기 전부터 시간을 재므로 측정값이 달라집니다.
