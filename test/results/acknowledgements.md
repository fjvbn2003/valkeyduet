# What survived a primary stop?

A client logged each acknowledged key. The primary process was killed while
the client was writing. In one trial, **9 of 3,100 acknowledged keys were
absent from the replica** even though the test had left the link connected.

## Reproduce

On an isolated Linux test host with Docker, run
`VALKEYDUET_RUNTIME=docker test/scenarios.sh t03` from the repository root.
[The scenario](../scenarios.sh) starts a fresh pair for each row.
[The client](../probe.py) sends sequential keys, records successful replies
and counts the keys found by `EXISTS` on B one second after the client exits.
This measures presence. It says nothing about value integrity or disk flushes.
Timing varies. Repeated runs can show different outcomes.

One KubeVirt guest, Ubuntu 24.04, Docker 29.1.3, Valkey 9.2.2, two containers.
Recorded 2026-12-14 UTC. Each row is one run.

| Before stopping A with SIGKILL | Acknowledged | Missing on B | Additional observations |
| --- | ---: | ---: | --- |
| Connected, 100,000 bytes per value, pipeline of 50, run 1 | 2,900 | 0 | |
| Same load, run 2 | 3,100 | 9 | No deliberate network fault |
| Disconnected for 2 s | 956 | 414 | Default settings |
| Disconnected for 2 s, `WAIT 1 100` | 522 | 0 | 11 more unconfirmed |
| Disconnected for 15 s, `--require-replica` | 2,434 | 1,893 | 919 refused |

During a separate planned switch under load (`t02`), the client recorded
238,902 acknowledgements and found every key on the new primary. A
coordinated switch gives the old primary time to transfer outstanding writes.

## How to respond

1. Stop writes and isolate the old writer independently before considering
   any promotion. Preserve both data sets and the client’s receipt log.
2. Count a write as replica-confirmed only when the write succeeded and
   [WAIT](https://valkey.io/commands/wait/) on the **same connection**
   returned at least one. Treat a timeout, disconnection or unknown response
   as an unresolved outcome. Check the operation ID before retrying.
3. Compare IDs and content digests against both nodes and the backup. Decide
   which discrepancies can be recovered. Require operator approval for any
   loss, role change and traffic restart.

A replica acknowledgement alone cannot guarantee a durable commit. The lag
setting in [Valkey replication](https://valkey.io/topics/replication/) does
not establish a hard recovery point objective.

## 한국어

연결을 끊지 않아도 100,000바이트 값을 50개씩 묶어서 쓸 때, 두 번째 실행에서는
클라이언트가 성공 응답을 받은 3,100건 중 9건이 복제본에 없었습니다. 2초간 연결을
끊은 시험에서는 956건 중 414건이 없었습니다. 같은 연결로 `WAIT 1 100`까지
확인한 522건은 모두 남았지만 11건의 결과는 확인할 수 없었습니다.

이 시험은 키의 존재 여부만 확인합니다. 원본 값과 디스크 기록 여부는 별도로
검증하세요. 쓰기를 막고 기존 쓰기 노드를 격리한 뒤, 양쪽 데이터와 클라이언트의
응답 기록을 보존하세요. 확인되지 않은 요청을 재시도하기 전에는 요청 ID로 처리
결과를 조회하세요. 운영자가 누락과 내용 차이를 확인하고 승인한 뒤에만 역할을
변경하고 트래픽을 재개하세요.
