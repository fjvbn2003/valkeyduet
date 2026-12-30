# 클라이언트를 현재 프라이머리로 보내기

[English](routing.md) · [모니터링](operations.ko.md) · [수동 복구](recovery.ko.md) · [처음으로](../README.ko.md)

`valkeyduet serve`는 노드 한 대의 역할을 HTTP 상태 검사로 알려 줍니다. 두 노드에
모두 묻는 로드 밸런서는 계획된 `switch`나 수동 `promote` 뒤에도 설정을 고치지 않고
새 프라이머리를 따라갑니다. `serve`는 읽기만 합니다. 노드를 승격하거나 클라이언트를
옮기거나 설정을 바꾸지 않습니다.

## 두 서버가 돌아와도 쓰기를 닫아 둘 때

이 문서 아래의 [HAProxy 설정](#haproxy)은 서버가 알려 준 역할을 따라갑니다.
**앱을 다시 열 때 별도 승인이 필요하다면** [Duet Lab의 승인 실습](https://github.com/fjvbn2003/duet-lab/blob/957ee88004d012a9788ded8b22fd4506c4ae1f8b/examples/approved_route/README.ko.md)을 먼저 해 보세요.
대상은 A 한 곳입니다. 검사에 실패하면 연결을 끊고 B로 넘기지 않습니다.
두 서버가 다시 정상이어도 운영자가 확인할 때까지 `HELD`가 유지됩니다.

A의 `/primary`와 B의 `/replica`가 성공하고 양쪽 `/health`도 통과한 상태를 연습합니다.
B에 아직 전달되지 않은 쓰기가 있는지는 앱이 성공으로 기록한 키와 값으로
확인하세요. 이전 주 노드의 격리도 따로 확인해야 합니다.

안내에 따라 HAProxy 3.2.31과 Lua 5.4.9를 준비한 뒤 Duet Lab의 최상위 폴더에서
아래 명령을 실행하세요. 첫 명령은 로컬에서 응답을 흉내 냅니다. 61초 전의 승인
번호가 거절되는지, 열려 있던 연결이 끊기는지 확인합니다. 다음 명령은
설명용 주소로 설정만 출력합니다.

```sh
python3 -B examples/approved_route/rehearse.py valkeyduet A --expiry --lang ko
python3 -B examples/approved_route/config.py valkeyduet A --a 192.0.2.11 --b 192.0.2.12
```

한쪽만 점검해도 이 경로는 중단됩니다. 프록시를 우회하는 직접 접속은 따로 막아야 합니다.

## 라우팅은 격리가 아닙니다

> - **승격하기 전에 이전 프라이머리부터 격리하세요.** 절차는
>   [수동 복구](recovery.ko.md)에 있습니다. 승격 뒤에 두 서버가 서로를 볼 수 없으면
>   양쪽 모두 `/primary`에 200을 답할 수 있습니다. 둘 다 프라이머리이고, 어느 쪽도
>   상대의 상태를 알 수 없기 때문입니다.
> - 503은 로드 밸런서가 새 연결을 보내지 않게 할 뿐입니다. 서버 주소를 아는
>   클라이언트는 여전히 직접 쓸 수 있습니다.
> - **이미 열린 세션은 누군가 끊을 때까지 남습니다.** 로드 밸런서가 끊어야 합니다
>   (HAProxy에서는 `on-marked-down shutdown-sessions`).
> - 응답은 보통 `--interval`만큼 지난 상태입니다. 이 노드에 대한 조회가 멈추면 조회를
>   포기할 때까지 마지막 응답이 남습니다. 그래도 `--stale-after`보다 오래 남지는
>   않습니다. `switch` 직후 잠깐은 두 서버가 모두 200을 답할 수 있습니다. 이때 이전
>   프라이머리는 쓰기를 `READONLY`로 거부하므로 양쪽에 쓰이지는 않습니다.

## 실행하기

서버마다 하나씩, 노드를 시작한 계정으로 실행합니다.

```sh
bin/valkeyduet serve                              # 127.0.0.1:8009 에서 응답
bin/valkeyduet serve --listen 192.0.2.11:8009     # 로드 밸런서가 다른 장비에 있을 때
curl -i http://127.0.0.1:8009/primary
```

로그인과 TLS가 없습니다. 이 포트에 닿는 사람은 누구나 역할을 볼 수 있습니다. 루프백이나
사설 주소를 쓰고 방화벽에서 로드 밸런서만 허용하세요. IPv6 주소는 `--listen '[::1]:8009'`처럼
대괄호로 묶습니다.

| 경로 | 200을 답하는 조건 | 그 밖에는 |
| --- | --- | --- |
| `/primary` | 이 노드가 프라이머리이고, 최근에 응답했으며, 쓰기를 받고, 상대가 프라이머리로 보이지 않습니다. | 503 |
| `/replica` | 이 노드가 복제본이고, 복제 연결이 살아 있으며, 로드를 마쳤고, 지연이 `--max-lag-bytes` 이내입니다. | 503 |
| `/health` | 두 노드가 `valkeyduet check`와 같은 검사를 통과합니다. 경보용이며 라우팅에는 쓰지 않습니다. | 503 |
| `/state` | 항상 답합니다. 역할, 지연, 응답이 지난 시간, 모든 원인을 담은 JSON입니다. | |

`GET`, `HEAD`, `OPTIONS`의 상태 코드는 같습니다. 다른 경로는 404, 다른 메서드는 405, 8 KiB를
넘는 요청은 431, 5초 넘게 걸리는 요청은 408입니다. 동시에 64개까지 연결을 받고, 넘는 연결은
바로 닫습니다.

503의 원인은 본문과 `/state`에 나옵니다.

| 원인 | 의미 |
| --- | --- |
| `not_primary`, `not_replica` | 노드의 역할이 다릅니다. |
| `local_unavailable` | 이 노드에 대한 마지막 조회가 실패했습니다. 실패한 조회는 곧바로 한 번 다시 합니다. |
| `local_stale` | `--stale-after` 안에 끝난 조회가 없습니다. |
| `split_brain` | 두 노드가 모두 프라이머리이고 서로 보입니다. 양쪽 모두 503을 답합니다. [한쪽을 고르세요](recovery.ko.md). |
| `writes_blocked` | Valkey가 쓰기를 거부하거나(저장 실패, `maxmemory`, 복제본 부재) 붙잡아 두고 있습니다(`CLIENT PAUSE`). |
| `local_only` | `up --for-rejoin`으로 연 노드입니다. 중재 서버의 [에이전트](witness.ko.md#에이전트의-응답)가 답했다면 접속을 막은 노드입니다. |
| `under_witness` | `up --witness`로 시작한 노드입니다. `serve` 대신 [에이전트](witness.ko.md)에 물어야 합니다. |
| `synchronizing`, `link_down`, `no_primary`, `replication_id_mismatch` | 복제본이 상대를 따라가지 않습니다. |
| `lag_exceeded`, `lag_unknown` | `--max-lag-bytes`를 지정했을 때, 너무 뒤처졌거나 프라이머리가 응답하지 않았습니다. |
| `node_identity` | 상대 주소가 이 노드로 되돌아옵니다. |

상대가 응답하지 않아도 `/primary`는 200을 유지합니다. 그러지 않으면 복제본이 멈췄을 때
쓰기까지 멈추기 때문입니다. 프라이머리로 보였던 상대는 그 응답이 `--stale-after`보다
오래될 때까지 프라이머리로 봅니다. 그래서 승격한 노드가 열리기까지 이전 프라이머리의 마지막
응답 이후 그만큼 걸릴 수 있습니다.

쓰기를 거부하는 프라이머리에는 로드 밸런서가 클라이언트를 전혀 보내지 않습니다. 읽기와
`DEL`도 막히고 열린 세션도 끊깁니다. 그 전에 `check`로 디스크와 `maxmemory`를 살피세요.
메모리는 `valkeyduet cli`처럼 직접 연결해서 비웁니다.

| 옵션 | 기본값 | |
| --- | --- | --- |
| `--listen HOST:PORT` | `127.0.0.1:8009` | |
| `--interval S` | 2 | 노드마다 조회하는 간격(초)입니다. |
| `--stale-after S` | 10 | 이보다 오래된 응답은 없는 것으로 봅니다. `--interval`의 두 배 이상이면서 `--interval`보다 1초 이상 길어야 하고, 최대 300입니다. 단조 시계로 잽니다. |
| `--max-lag-bytes N` | 제한 없음 | `/replica`와 `/health`에 적용합니다. |

조회 한 번에 컨테이너 안에서 `valkey-cli` 하나가 실행됩니다. HTTP 요청은 마지막 결과만 읽고
새 조회를 시작하지 않습니다. 응답 없이 멈춘 조회는 컨테이너 안에서도 끝냅니다.

노드가 멀쩡해도 조회 하나가 실패할 수 있습니다. 조회하던 클라이언트 프로세스가 강제로 종료된
경우가 그렇습니다. 이때는 다시 한 조회가 끝날 때까지만 503을 답하고, 새 응답을 받은 다음에야
200으로 돌아갑니다. 노드가 정말 멈췄다면 처음 실패한 조회부터 503입니다. 다시 한 조회도
실패하면 그다음 조회는 다음 간격까지 기다립니다.

응답은 다음 조회가 끝날 때까지 계속 오래됩니다. 조회 한 번이 `--interval`보다 오래 걸리는
장비에서는 `--stale-after`를 늘리세요. 그러지 않으면 멀쩡한 노드가 이따금 `local_stale`로
답합니다.

## systemd 사용자 유닛으로 실행하기

[valkeyduet-serve.service](../examples/routing/valkeyduet-serve.service)를
`~/.config/systemd/user/`에 복사하고 실제 경로와 주소로 고칩니다.

CI에서 systemd 255로 실행했습니다. 노드가 없을 때는 503을, 노드가 올라온 뒤에는 200을
답했습니다. SIGKILL로 종료시키면 2.3초 뒤에 다시 답했습니다([로그](../test/results/routing-ci-ubuntu-systemd.log)).

```ini
[Unit]
Description=valkeyduet role checks for a load balancer

[Service]
ExecStart=/usr/bin/python3 %h/valkeyduet/bin/valkeyduet serve --listen 192.0.2.11:8009
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now valkeyduet-serve
loginctl enable-linger "$USER"
journalctl --user -u valkeyduet-serve     # 응답이 바뀔 때마다 한 줄
```

이 유닛은 부팅할 때 자동으로 시작해도 됩니다. 노드가 실행되기 전에는 503을 답하며, 노드를
대신 시작하지 않습니다. Podman도 설치된 서버에서 Docker를 쓴다면 `[Service]` 아래에
`Environment=VALKEYDUET_RUNTIME=docker`를 추가하세요.

## HAProxy

> 이 설정은 복구 후 별도 승인 없이 연결을 다시 받을 수 있습니다.
> 승인이 필요하면 [목적지 하나만 지정하는 설정](#두-서버가-돌아와도-쓰기를-닫아-둘-때)을 사용하세요.

파일은 [haproxy.cfg](../examples/routing/haproxy.cfg)에 있습니다.

CI에서 HAProxy 2.8.30을 클라이언트와 노드 두 대 사이에 두고 실행했습니다. 모두 한 서버
안에서 돌렸습니다([시험한 범위](#시험한-범위)). 고친 파일은 `haproxy -c -f haproxy.cfg`로
검사하고, 사용하기 전에 전환을 연습하세요.

```text
# Role checks only. This file does not require approval to resume connections.
# See docs/routing.md for the operator-controlled route.
global
    maxconn 4096

defaults
    mode tcp
    timeout connect 3s
    timeout check 3s
    timeout client 1h
    timeout server 1h

frontend valkey_write
    bind 127.0.0.1:6379
    # Two servers that both say "primary" are a split brain. Take no new clients.
    tcp-request connection reject if { nbsrv(valkey_primary) gt 1 }
    default_backend valkey_primary

backend valkey_primary
    option httpchk GET /primary
    http-check expect status 200
    default-server check port 8009 inter 2s downinter 1s fall 2 rise 1 on-marked-down shutdown-sessions
    server valkey1 192.0.2.11:6379
    server valkey2 192.0.2.12:6379

# Replicas lag. Use this port only for reads that may be old.
frontend valkey_read
    bind 127.0.0.1:6380
    default_backend valkey_replica

backend valkey_replica
    option httpchk GET /replica
    http-check expect status 200
    default-server check port 8009 inter 2s downinter 1s fall 2 rise 1 on-marked-down shutdown-sessions
    server valkey1 192.0.2.11:6379
    server valkey2 192.0.2.12:6379
```

- `tcp-request connection reject` 줄은 두 서버가 모두 프라이머리라고 답할 때, 즉 스플릿
  브레인일 때 새 클라이언트를 받지 않습니다.
- 복제본은 뒤처집니다. 6380 포트는 오래된 값을 읽어도 되는 조회에만 쓰세요.
- 애플리케이션이 있는 장비나, 애플리케이션만 닿을 수 있는 주소에서 받으세요.
- `on-marked-down shutdown-sessions`는 이전 프라이머리로 열린 세션을 끊습니다. 쓰기를 보내던
  클라이언트는 결과를 알 수 없는 것으로 보고 확인해야 합니다.
- `fall`은 2 이상으로 두세요. 멀쩡한 프라이머리도 조회 하나가 실패하면 잠깐 503을 답합니다.
  `fall 1`이면 그것만으로 모든 세션이 끊깁니다.
- 서버를 `backup`으로 지정하지 마세요. 둘 다 프라이머리라고 답해도 HAProxy가 한 대로 세기
  때문에 `reject` 줄이 동작하지 않습니다.
- `reject` 줄은 새 연결만 막습니다. 프라이머리가 둘이어도 두 서버 모두 정상으로 보이므로,
  이미 열려 있던 세션은 이전 프라이머리에 계속 씁니다.
- 복제본이 멈추면 읽기 포트에 연결할 서버가 없습니다. 애플리케이션이 쓰기 포트를 쓰게 하거나
  실패로 처리하세요. 프라이머리가 멈췄을 때도 마찬가지입니다. 복제 연결이 끊긴 동안에는
  `/replica`도 503이기 때문입니다.

## keepalived

CI에서 keepalived 2.2.8을 한 서버의 네트워크 네임스페이스 두 개에서 실행했습니다.
`/primary`에는 `serve` 대신 시험용 서버가 답했습니다([시험한 범위](#시험한-범위)).

keepalived는 주소 하나를 두 서버 사이에서 옮깁니다. 양쪽에
[keepalived.conf](../examples/routing/keepalived.conf)를 두고, 두 번째 서버에서는
`unicast_src_ip`와 `unicast_peer`의 주소를 맞바꿉니다.

```text
global_defs {
    script_user nobody
    enable_script_security
}

vrrp_script valkey_primary {
    script "/usr/bin/curl -fsS -o /dev/null -m 2 http://127.0.0.1:8009/primary"
    interval 2
    timeout 3
    fall 2
    rise 1
}

vrrp_instance valkey {
    state BACKUP
    nopreempt
    interface eth0
    virtual_router_id 61
    priority 100
    advert_int 1
    unicast_src_ip 192.0.2.11
    unicast_peer {
        192.0.2.12
    }
    virtual_ipaddress {
        192.0.2.10/24
    }
    track_script {
        valkey_primary
    }
}
```

- 스크립트에 `weight`가 없으므로 검사에 실패한 서버는 주소를 내려놓습니다. 양쪽 모두
  `nopreempt`를 켠 `BACKUP`으로 시작하므로, 돌아온 서버가 주소를 다시 가져가지 않습니다.
- keepalived는 세션을 끊지 않습니다. 주소가 옮겨 가면 그 주소로 연결했던 클라이언트는 자기
  제한 시간까지 기다립니다. 클라이언트에 시간 제한과 TCP keepalive를 설정하거나, 이 주소 뒤에
  HAProxy를 두세요.
- 스플릿 브레인도 알아채지 못합니다. 서로 끊긴 두 서버가 모두 프라이머리이면 양쪽이 같은
  주소를 가집니다.
- `--publish 192.0.2.11:6379:6379`로 연 포트는 192.0.2.10으로는 응답하지 않습니다. HAProxy가 그
  주소에서 받게 하거나, 그 주소까지 포함해 게시하고 방화벽에서 포트를 제한하세요.

## 시험한 범위

`test/scenarios.sh`의 `t15`는 실제 노드 두 대에 `--interval 0.5`로 `serve`를 하나씩 띄웁니다.
전환, 쓰기 거부, 얼어붙은 프라이머리, 멈춘 프라이머리, 수동 승격을 거치는 동안 응답이 상태를
따라가는지 확인했습니다. 걸린 시간은 [한 번 실행한 로그](../test/results/routing-arm64-docker.log)에
있습니다.

기본 간격으로 띄운 `serve`에서는 프라이머리에 대한 조회를 하나씩 세 번 실패하게 했습니다.
arm64 장비 한 대에서 50 ms마다 물었을 때 `/primary`가 200이 아니었던 시간은
[102~121 ms](../test/results/lost-probe-arm64-docker.log)였습니다. 조회를 다시 하지 않던 이전
코드에서는 [2057~2123 ms](../test/results/lost-probe-before-arm64-docker.log)였습니다.

`test/test_serve.py`는 위의 원인을 컨테이너 없이 모두 검사합니다. HAProxy, keepalived,

`test/routing.sh`는 저장소에 있는 세 파일을 그대로 실행합니다. 주소, 포트, 경로, 컨테이너
이름만 바꿉니다.

세 부분 모두 Ubuntu 24.04 CI에서 통과했습니다. 런타임마다 한 번씩 실행했고, 서버 두 대
사이에서는 시험하지 않았습니다.

| 단계 | Docker 28.0.4 | Podman 4.9.3 |
| --- | --- | --- |
| HAProxy, `switch`: 쓰기가 받아들여지지 않은 시간 | 3.2초 | 4.8초 |
| HAProxy, `switch`: 이전 프라이머리에 열려 있던 세션이 닫히기까지 | 3.3초 | 5.3초 |
| HAProxy, 프라이머리를 멈추고 스크립트가 다른 노드를 승격: 쓰기가 받아들여지지 않은 시간 | 21.7초 | 21.6초 |
| HAProxy, 서로 볼 수 없는 프라이머리 둘: 10초 동안 받아들인 새 쓰기 | 494건 중 0건 | 490건 중 0건 |

로그: [HAProxy와 Docker](../test/results/routing-ci-ubuntu-haproxy-docker.log),
[HAProxy와 Podman](../test/results/routing-ci-ubuntu-haproxy-podman.log),
[keepalived](../test/results/routing-ci-ubuntu-keepalived.log), [systemd](../test/results/routing-ci-ubuntu-systemd.log).

- `switch` 뒤에 걸리는 시간은 대부분 HAProxy가 2초 간격의 검사에 두 번 실패할 때까지
  기다리는 시간입니다. 전환 명령은 0.6초와 1.0초가 걸렸습니다.
- 승격에 걸린 시간은 실제 장애에서 걸리는 시간이 아닙니다. 스크립트는 약 10초 동안
  HAProxy가 거부하는지만 확인했고, 이어서 약 10초 동안 끊긴 연결을 기다리고 계획을 세워
  승격했습니다. 사람이 하면 더 오래 걸립니다.
- 프라이머리가 둘일 때, 승격 전에 열린 세션은 이전 프라이머리에 계속 썼습니다. 이 세션은
  연결이 복구되고 3~5초 뒤에 닫혔습니다.
- keepalived는 응답이 바뀌고 3.9초 뒤에 주소를 옮겼고, 그중 0.6초 동안은 어느 쪽에도 주소가
  없었습니다. 양쪽이 서로 끊긴 채 모두 200을 답하는 동안에는 양쪽이 같은 주소를 가졌습니다.

```sh
test/routing.sh                  # 세 부분 모두. Linux가 필요합니다
test/routing.sh haproxy          # 한 부분만
```

필요한 프로그램이 없는 부분은 건너뛰고, 이때 종료 상태는 77입니다. HAProxy가 없어도 첫
부분은 단계마다 `serve`가 로드 밸런서에 무엇을 답하는지 검사합니다. keepalived 부분에는
root 권한이나 비밀번호 없는 `sudo`가 필요합니다. systemd 부분은 고유한 이름의 유닛을
`~/.config/systemd/user/`에 만들고 끝나면 지웁니다.
