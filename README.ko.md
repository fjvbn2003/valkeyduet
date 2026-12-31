# valkeyduet

[English](README.md) · [그림으로 보기](#128개-중-b에-남은-키-64개) · [빠른 시작](#빠른-시작) · [모니터링과 복구](docs/operations.ko.md) · [로드 밸런서](docs/routing.ko.md) · [Wiki](https://github.com/fjvbn2003/valkeyduet/wiki) · [기여 안내](CONTRIBUTING.ko.md) · [보안 제보](SECURITY.md) · [![CI](https://github.com/fjvbn2003/valkeyduet/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fjvbn2003/valkeyduet/actions/workflows/ci.yml)

**Valkey 서버 두 대에서 언제 쓰기 역할을 넘길지 직접 결정합니다.**
정기 점검에는 `switch`를 사용하고, 장애 시에는 수동 승격 전에 데이터 유실 위험을
확인합니다. 이전 프라이머리를 다시 연결할 때 사라질 키도 미리 볼 수 있습니다.
Podman 또는 Docker에 프라이머리 한 대와 복제본 한 대를 둡니다.
기본 구성에는 Sentinel이나 세 번째 투표 노드가 없고 자동으로 승격하지 않습니다.

[SET은 128건 성공했는데 B에는 키가 64개만 남은 실험](https://fjvbn2003.github.io/duet-lab/cases/ko/valkeyduet.html). 복제 연결을 끊고 A를 멈췄습니다. A를 격리할 수 없다면 B를 읽기 전용으로 유지하세요. 최근 하트비트만으로 남은 쓰기 건수를 알 수 없습니다. [설치 없이 재생](https://fjvbn2003.github.io/duet-lab/?engine=valkey&lang=ko).

## 복제본에서 읽은 이전 값

`main`에서 **Code → Download ZIP**을 선택하고 압축을 푼 `valkeyduet-main` 폴더에서 실행하세요. Git으로 받았다면 저장소 최상위 폴더를 사용하세요.

[별도 시험](test/results/two-guest.json)에서 두 VM 사이의 연결을 끊고 A에 `v2`를 썼습니다. Python 3.9 이상으로 양쪽에서 Valkey 키 하나를 읽은 기록을 재생합니다. 서버 접속이나 설정 변경은 없습니다.

```sh
python3 -I -B test/replay.py --lang ko
```

예상 출력

```text
valkeyduet  기록 재생
연결  A=v1  B=v1  검사 통과
단절  A=v2  B=v1  peer_unavailable
재연결  A=v2  B=v2  검사 통과
```

연결이 돌아오자 두 곳에서 이 키의 값이 `v2`로 일치했습니다. 다른 키가 B에 도착했는지는 따로 확인해야 합니다. A를 격리하고 쓰기 내역을 대조할 때까지 B는 읽기 전용으로 두세요.

### 128개 중 B에 남은 키 64개

[![격리한 A의 사본에는 키 128개가 있고 B에는 처음 64개만 남았습니다.](docs/recovery.ko.svg)](https://fjvbn2003.github.io/duet-lab/flow.html?tool=valkeyduet&lang=ko&step=1)

이번에는 키 128개에 대한 성공 응답을 기록하고 A를 멈췄습니다. B에는 연결을 끊기 전에 쓴 64개만 남았습니다. 원래 A의 볼륨을 격리해 열었을 때는 128개가 모두 있었습니다. 이 차이를 확인하는 동안 B는 읽기 전용으로 유지했습니다.

[직접 조작하기](https://fjvbn2003.github.io/duet-lab/flow.html?tool=valkeyduet&lang=ko&step=1) · [짧은 GIF 보기](https://fjvbn2003.github.io/duet-lab/animations/valkeyduet.ko.gif) · [복구 전 확인 순서](https://github.com/fjvbn2003/duet-lab/wiki/Recovery-decisions-KO)

## 배포 전 확인 사항

> **복제본이 응답하더라도 바로 쓰기를 보내지 마세요.** 두 노드 사이의 통신이
> 끊긴 상태라면 이전 주 노드가 여전히 쓰기를 받을 수 있습니다. 복제본은 자동으로
> 승격되지 않습니다. [수동 복구](docs/recovery.ko.md) 전에 격리와 누락 내역을 확인하세요.
>
> - **성공 응답이 복제 완료를 보장하지 않습니다.** t03에서 복제 연결을 끊고 2초간
>   더 쓴 뒤 주 노드를 정지했습니다. 한 호스트에서는 976건 중 417건, 다른 호스트에서는
>   654건 중 286건이 복제본에 없었습니다. 단절 뒤 성공한 쓰기가 전부 빠졌습니다.
>   `--require-replica`를 켜고 15초 뒤 정지했을 때도 각각 2,019건과 1,482건이 빠졌습니다.
> - **연결 상태만으로 판단하기 어렵습니다.** 연결된 상태에서 각 호스트의 주 노드를 여덟 번씩
>   정지했을 때는 성공한 557,902건과 67,114건이 모두 남았습니다. [VM 두 대 시험](docs/two-host-test.md)도
>   여섯 번 모두 누락이 없었습니다. 반면 [100 kB 값 50개를 묶어 보낸 실험](test/results/acknowledgements.md)에서는
>   연결이 유지됐는데도 **3,100건 중 9건이 복제본에 없었습니다**.
> - **이전 주 노드로 들어가는 트래픽을 차단하세요.** 저장된 역할이 주 노드이면
>   재시작할 때 복제본을 확인합니다. 이미 실행 중인 프로세스나 구버전은 외부에서
>   격리해야 합니다. [컨테이너 내부에서만 열기](docs/recovery.ko.md#returning-primary)로
>   차이를 검토하세요. 재가입할 때 기존 데이터는 스냅샷으로 보관합니다.

> - **앱의 연결을 따로 전환하세요.** 앱에 두 주소를 모두 설정하거나 로드 밸런서가
>   [`valkeyduet serve`](docs/routing.ko.md)로 주 노드를 찾도록 합니다. 라우팅을
>   바꿔도 직접 연결이 남을 수 있으므로 이전 주 노드를 먼저 격리하세요.
>
> [중재 서버를 쓰는 실험](docs/witness.ko.md)은 세 번째 장비가 필요한 별도 구성입니다.
> 이 문서의 두 노드 복구에는 사용하지 않습니다.

기본 실행 파일은 Python 표준 라이브러리만 사용합니다.

- 두 노드 구성에 필요한 설정으로 컨테이너를 띄우거나, 같은 구성을 Podman Quadlet
  유닛으로 써 줍니다(`up`, `quadlet`).
- 누가 primary인지, replica가 따라오고 있는지, 얼마나 뒤처졌는지, 쓰기를 받는지,
  쓰기 한 건이 도착하는 데 얼마나 걸리는지, 두 노드의 Valkey 버전이 무엇인지 알려
  줍니다(`status`).
- HAProxy, keepalived 같은 로드 밸런서가 primary를 따라가도록 역할을 HTTP로
  답합니다(`serve`).
- 연결된 두 노드의 역할과 복제 상태를 확인하고 계획된 전환을 시작합니다(`switch`).
- primary가 사라졌을 때, 무엇을 잃을 수 있는지 먼저 알리고 replica를 primary로
  올립니다(`promote`).
- 돌아온 옛 primary를, 그 노드에만 있는 데이터를 보여 주고 스냅샷을 남긴 다음
  replica로 되돌립니다(`rejoin`).
- 두 데이터를 키 하나하나 비교합니다(`verify`).
- 이미지를 받아 올 수 없는 서버로 Valkey 이미지를 파일로 옮깁니다(`bundle`,
  `load`).
- `version`으로 도구, 런타임, 서버 버전과 이미지의 다이제스트를 확인합니다.

[서버 두 대, 처음부터 끝까지(영문)](examples/README.md) · [설계 노트](docs/design.md) · [실측한 시나리오](docs/scenarios.md) · [변경 이력](CHANGELOG.md)

valkeyduet [0.1.0](CHANGELOG.md)은 실험 단계입니다. Valkey 9.2.2 컨테이너 두 개를
한 호스트에서 실행해 시험했습니다. Rocky Linux 9.8(x86_64)에서 rootless Podman
5.8.2를 사용했고, macOS(arm64)에서는 Docker Desktop의 Docker 29.7.2를 썼습니다.
GitHub의 Ubuntu 러너에서도 Docker와 rootless Podman으로 각각 같은 시나리오를
실행합니다. 버전, 이미지 다이제스트와 로그는 [실측 환경](#실측-환경)에서 확인하세요.

[VM 두 대를 쓴 후속 시험](docs/two-host-test.md)에서는 쓰기 도중 양방향 전환,
주 서버 강제 종료 여섯 번, 양쪽이 동시에 주 서버가 된 상태의 감지와
스냅샷을 검증한 뒤 재합류하는 과정까지 확인했습니다.
라이선스는 [MIT No Attribution](LICENSE)입니다.

<a id="왜-sentinel-이나-valkey-cluster-가-아닌가"></a>

## Sentinel과 Valkey Cluster의 전환 조건

Sentinel은 감시자 두 개 중 하나만 남았을 때 전환을 승인할 수 있는지 시험했습니다.
쓰기 누락을 측정한 실험에는 Sentinel을 넣지 않았습니다. Valkey Cluster는 구성하지 않았습니다.

- **Sentinel**에서 [설정한 정족수](https://valkey.io/topics/sentinel/)는 장애를
  판정하는 데 필요한 표의 수입니다. 전환을 승인하려면 별도로 과반수가
  필요합니다. Sentinel 두 개 중 하나만 남으면 정족수를 1로 낮춰도 혼자서는
  전환을 승인할 수 없습니다. 공식 문서에서는 서로 독립적으로 장애가 발생하는
  환경에 Sentinel 세 개 이상을 두도록 권장합니다.
- **Valkey Cluster**는 primary의 과반이 장애 조치에 동의해야 하므로 primary 세
  대부터 시작합니다.
- **서로 복제하는 primary 두 대**는 오픈소스 Valkey에 없습니다.

이 구성에서는 Valkey가 데이터를 복제하고 운영자가 승격을 승인합니다.

[Sentinel 두 개 중 하나만 멈춘 실험](test/results/acknowledgements.md#sentinel-하나만으로-승인할-수-있나요)에서는
두 서버가 모두 정상이었지만 감시자 한 개로는 장애 감지 기준이 1이어도
전환 승인을 받을 수 없었습니다.

[정상 상태에서 수동 명령 네 가지 비교](test/results/acknowledgements.md#수동-명령-후-어느-쪽에서-쓸-수-있을까요)에서
기본 `FAILOVER`로 충분한 경우와 A를 격리하지 않고 B를 분리할 때의 결과를
확인할 수 있습니다. 테스트 전용 장비에서 `make compare`로 재현하세요.

[쓰기 중단 시험](test/results/acknowledgements.md#한국어)에서 일반 SET,
`WAIT 1 100`, 서버 지연 제한의 차이를 확인하세요. 값이 같아도 서로 다른 시점에
만료될 수 있습니다. 복구할 때는 [필드 만료와 스트림 상태](test/results/verify-scope.md#한국어)도
확인하세요.

## 빠른 시작

처음에는 실제 계정과 데이터가 없는 시험용 노드 두 대를 사용하세요. [설치와 롤백](https://github.com/fjvbn2003/duet-lab/blob/main/docs/deployment.ko.md)에서 검증한 클라이언트를 준비하는 방법을 확인하세요. 도구를 이전 버전으로 돌려도 엔진 데이터는 복원되지 않습니다.

포트는 기본적으로 `127.0.0.1`에만 게시됩니다. 두 서버를 연결할 때는 아래 예시 주소를
서로 통신할 수 있는 각 서버의 사설망 주소로 바꾸세요. [포트와 업그레이드](docs/operations.ko.md#포트-설정)

두 서버에 Podman(실측 5.8.2. Podman 문서에 따르면 Quadlet은 4.4 이상)이나
Docker(실측 29.7.2), Python 3.6 이상(실측 3.9.25, 3.9.6), Valkey 이미지가 있어야
합니다. 상대 서버에서 6379 포트에 닿을 수 있어야 하고, 그 밖의 포트는 회선을
건너지 않습니다.

따로 지정하지 않으면 Podman을 씁니다(`--runtime docker` 또는
`VALKEYDUET_RUNTIME=docker`로 바꿉니다). Docker만 있고 Podman이 없는
호스트에서는 알아서 Docker를 고릅니다.

이미지를 받아 올 수 없는 서버에는 파일로 가져갑니다.

```sh
bin/valkeyduet bundle                    # 이미지가 있는 곳에서. valkeyduet-image.tar 와 .sha256 을 씁니다
bin/valkeyduet load valkeyduet-image.tar # 두 파일을 옮긴 뒤 서버마다
```

그다음입니다.

```sh
(umask 077; set -C; bin/valkeyduet secret > duet.secret)  # 한 번만 생성하고 두 서버에 안전하게 배포

# 서버 1 에서
bin/valkeyduet up --role primary --peer 192.0.2.12 --announce 192.0.2.11 \
  --publish 192.0.2.11:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
# 서버 2 에서
bin/valkeyduet up --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
  --publish 192.0.2.12:6379:6379 --secret-file duet.secret --data /srv/valkeyduet

bin/valkeyduet status
bin/valkeyduet verify
```

```text
$ bin/valkeyduet status
this node                          primary, Valkey 9.2.2, 0 keys
peer                               replica of 10.94.0.11:6379, Valkey 9.2.2, 0 keys
replication link                   up, last data from the primary 1 s ago
replica is behind by               0 bytes (primary at offset 289)
a write here reaches the peer      0.3 ms
writes without a replica           accepted
HEALTHY
```

같은 쌍에 키 200001개를 넣은 뒤의 `verify`는 `IDENTICAL: 200001 keys`를
출력했습니다.

replica로 가는 회선을 끊고 12초 뒤에 primary에서 본 모습입니다(종료 코드 1).

```text
this node                          primary, Valkey 9.2.2, 1000 keys
peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.12:6379: Connection timed out)   <--
replication link                   no replica connected   <--
writes without a replica           accepted
DEGRADED
```

(x86_64 호스트 시험 장치의 출력입니다. 두 노드가 한 대 안의 컨테이너이고,
`10.94.0.0/24`는 시험 장치가 두 서버 사이 회선 대신 쓰는 네트워크입니다.
카나리아 시간은 실제 네트워크에서 나올 값이 아닙니다.)

`--role`은 처음 띄울 때만 쓰입니다. 그 뒤로는 데이터 디렉터리가 노드의 역할을
기억하므로, `switch`로 replica가 된 노드는 재부팅 뒤에도 replica입니다.

`up`은 무작위 관리자 비밀번호를 `~/.config/valkeyduet/valkeyduet/`에 만들고,
그 디렉터리를 컨테이너에 읽기 전용으로 붙입니다. 노드에서 관리자 세션을 열려면
다음과 같이 합니다.

```sh
bin/valkeyduet cli            # 이 노드의 관리자로 valkey-cli
bin/valkeyduet cli dbsize
```

애플리케이션은 primary의 6379 포트에 접속합니다. switch 뒤에는 옛 primary가
쓰기에 `READONLY`로 답하므로, 애플리케이션이 다른 노드로 다시 시도해야 합니다.
그러려면 두 주소를 모두 알거나 [primary를 따라가는 로드
밸런서](docs/routing.ko.md)를 거쳐야 합니다. 애플리케이션용 ACL 사용자는 파일에 적어 두 노드의
`up`에 `--extra-config`로 넘기십시오. ACL 사용자는 복제되지 않습니다(arm64
호스트에서 손으로 한 번 확인했습니다.
[docs/scenarios.md](docs/scenarios.md#supplementary-check) 참고).

이미지 파일을 만드는 데서 시작해 돌아온 옛 primary를 되돌리는 데까지, 전체 순서와
명령마다의 실제 답은 [examples/README.md](examples/README.md)에 있습니다.

<a id="systemd-로-띄우기-rootless-podman"></a>

### rootless Podman 컨테이너를 systemd로 시작하기

```sh
bin/valkeyduet quadlet --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
  --publish 192.0.2.12:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
systemctl --user daemon-reload
systemctl --user start valkeyduet
loginctl enable-linger "$USER"     # 이것이 없으면 로그아웃할 때 컨테이너가 멈춥니다
```

x86_64 호스트에서 쟀습니다(t11). 만들어진 유닛을 systemd가 띄웠고, 그 노드가
primary를 따라갔으며, 그 노드를 상대로 `switch`와 `verify`가 동작했습니다.

새 유닛은 부팅 시 자동 시작하지 않습니다. `loginctl`은 사용자 세션을 유지합니다.
재부팅 후 상대의 상태와 양쪽 역할을 확인하고 직접 시작하세요.
[이전 재시작 정책의 두 VM 기록](test/results/operations.md#rolling-reboot)과
[업그레이드 절차](docs/recovery.ko.md)를 참고하세요.

## 운영 상태 확인

설정이 끝나면 주기적인 점검에는 읽기 전용 `check`를 사용합니다.
역할과 복제 ID, 연결 및 오프셋 차이를 확인합니다. `status`는 기본적으로 복제 경로에 시험 메시지도 보냅니다.
두 명령 모두 키를 쓰지 않고 프라이머리가 쓰기를 받는지 확인합니다. 저장 실패나 `maxmemory` 때문에
쓰기를 거부하는 프라이머리는 정상으로 보지 않습니다.

```sh
bin/valkeyduet check --json
bin/valkeyduet check --prometheus --max-lag-bytes 1048576
```

정상은 종료 코드 0, 이상 감지는 1입니다. 위 기준값은 예시입니다.
관리자 접속에 실패해도 복제 연결은 살아 있을 수 있습니다. 승격을 결정하기 전에 이전 프라이머리를 격리합니다.

로드 밸런서가 프라이머리를 따라가게 하려면 [`serve`](docs/routing.ko.md)를 실행합니다.

[운영 가이드](docs/operations.ko.md)에서 지표와 복구 순서를 확인하거나
[Duet Lab](https://github.com/fjvbn2003/duet-lab/blob/main/README.ko.md)에서
`./duet-lab run valkey --report replay.html`로 임시 노드 두 대의 통신 단절을 재현할 수 있습니다.

## 명령

모든 명령은 노드에서 실행하고, 그 노드의 컨테이너(`--name`, 기본값
`valkeyduet`)를 다룹니다. 상대 노드의 무언가를 바꾸는 명령은 `switch` 하나뿐입니다.

| 명령 | 하는 일 |
|---|---|
| `secret` | `--secret-file`에 쓸 무작위 비밀값을 출력합니다. |
| `up --role primary\|replica --peer HOST[:PORT] --secret-file F` | 이 노드의 컨테이너를 띄웁니다. `--dry-run`은 `podman run`이나 `docker run` 줄만 출력합니다. `--alone`은 [하나 남은 주 노드](docs/recovery.ko.md#restarting-the-only-remaining-node)를 시작합니다. `--restore FILE`은 새 주 노드에 [RDB 백업](docs/recovery.ko.md#both-copies-are-lost)을 넣습니다. |
| `quadlet ...` | 같은 컨테이너를 Podman Quadlet 유닛으로 씁니다. |
| `down` | 컨테이너를 멈추고 지웁니다. 데이터와 설정은 남습니다. |
| `check [--json] [--max-lag-bytes N]` | 읽기 전용 복제 상태 점검. `--prometheus` 출력도 지원합니다. |
| `serve [--listen HOST:PORT]` | [로드 밸런서](docs/routing.ko.md)를 위한 읽기 전용 HTTP 역할 검사. `/primary`, `/replica`, `/health`, `/state`에 답합니다. |
| `status [--json]` | 두 노드의 역할과 Valkey 버전, 복제 연결, replica가 뒤처진 바이트 수, primary가 쓰기를 받는지, 카나리아가 replica에 닿는 시간. 정상이면 종료 코드 0, 아니면 1. |
| `switch` | Valkey의 `FAILOVER`로 역할을 계획적으로 맞바꿉니다. 두 노드가 모두 살아 있어야 합니다. 어느 쪽에서 실행해도 됩니다. |
| `promote --plan [--solo]` | 승격 후보와 손실 위험을 검토합니다. [승인 절차](docs/recovery.ko.md)를 거쳐야 역할이 바뀝니다. |
| `rejoin [--yes]` | 옛 primary 였던 이 노드를 상대의 replica로 만듭니다. `--yes`가 없으면 이 노드에만 있는 것을 보여 주기만 합니다. 있으면 이 노드의 쓰기를 붙잡아 두고 스냅샷부터 남깁니다. |
| `verify [--wait N] [--min-keys N] [--summary] [--ignore-ttl] [--json]` | 키, 만료 시각, 스트림 처리 상태를 비교합니다. 일치 0, 차이 1, 비교 불가 2. [검사 범위와 비용](docs/operations.ko.md#두-복사본-비교하기) |
| `cli [인자]` | 이 노드의 관리자로 `valkey-cli`를 실행합니다. |
| `bundle [--out FILE]` | Valkey 이미지를 tar 파일로 저장하고 옆에 `FILE.sha256`을 씁니다. 이미지를 받아 오지는 않으므로 그 장비에 이미지가 있어야 합니다. |
| `load FILE` | FILE을 `FILE.sha256`과 대조해서 다르면 거부합니다. 같으면 올린 뒤 이미지의 id와 플랫폼을 출력하고, 이 호스트와 프로세서 종류가 다른 이미지면 경고합니다. |
| `version` | valkeyduet, Python, 런타임의 버전, 이 노드 컨테이너의 이미지와 그 id·플랫폼·런타임이 보여 주는 digest, Valkey 서버 버전. 컨테이너가 없으면 `up`이 쓸 이미지를 설명합니다. |

`bin/duetwitness`는 선택 기능인 세 번째 장비를 위한 별도 명령입니다.
[안내서](docs/witness.ko.md)가 따로 있고, 위의 명령은 이것 없이도 모두 동작합니다.

`up`과 `quadlet`은 이 밖에 `--data`(이름 있는 볼륨 또는 호스트 디렉터리),
`--publish`(기본값 `127.0.0.1:6379:6379`), `--network`, `--image`, `--conf`, `--announce`,
`--require-replica`, `--max-lag`, `--persistence aof|rdb|none`, `--backlog-size`,
`--repl-timeout`, `--extra-config`, `--replace-data`를 받습니다. 컨테이너를
다루는 명령은 모두 `--runtime podman|docker`를 받습니다.

각 노드의 `--announce HOST[:PORT]`에는 상대 노드가 `--peer`로 사용하는 주소를
정확하게 지정하세요. 기존 주 노드는 복제본이 이 주소를 따라가는지 확인한 뒤
시작합니다. 두 노드가 모두 정지했다면 복제본을 먼저 시작하세요.
업그레이드나 디스크 교체, 기존 주 노드 복귀 전에는
[재시작과 격리 절차](docs/recovery.ko.md)를 확인하세요.

## 역할을 바꾸는 세 가지 방법

방법마다 잃을 수 있는 것이 다릅니다.

| 상황 | 명령 | 쓰기를 잃는가 |
|---|---|---|
| 두 노드가 모두 살아 있고 상대를 primary로 삼고 싶다(점검, 재부팅) | `switch`, 어느 노드에서든 | t02에서 누락 0건 |
| primary가 사라졌다 | replica에서 [수동 복구](docs/recovery.ko.md) | replica가 받지 못한 만큼(t03) |
| 하나 남은 주 노드를 재시작해야 함 | 격리 기록과 함께 [`up --alone`](docs/recovery.ko.md#restarting-the-only-remaining-node), 또는 다른 장비에 빈 복제본부터 시작 | 사라진 노드에만 있는 쓰기는 포기 |
| 승격 뒤 이전 주 노드 복귀 | [`up --for-rejoin`](docs/recovery.ko.md#returning-primary)으로 차이를 확인한 후 `rejoin --yes` | 이전 주 노드에만 있는 키를 스냅샷으로 보관한 뒤 교체 |
| 두 사본을 모두 잃음 | 한 노드에서 [`up --restore FILE`](docs/recovery.ko.md#both-copies-are-lost), 다른 노드는 빈 복제본으로 시작 | 백업 뒤의 쓰기 전부 |

### switch

```text
$ bin/valkeyduet switch
switched in 82 ms: the peer is now the primary (it was 0 bytes behind when the switch began)
the old primary follows it again after 82 ms (partial resync)
```

Valkey가 primary의 쓰기를 붙잡아 두고, replica가 전부 받을 때까지 기다린 다음
역할을 넘깁니다. 쓰고 있던 클라이언트는 한 번 멈췄다가 옛 primary에게서
`READONLY` 오류를 받습니다. 클라이언트 하나가 낼 수 있는 가장 빠른 속도로 쓰는
동안, 호스트마다 switch를 여덟 번 했습니다(t02).

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| 상대가 primary가 되기까지 | 82, 541, 613, 481, 415, 461, 308, 537 ms | 430, 531, 416, 995, 130, 986, 101, 994 ms |
| 클라이언트의 확인 응답 사이 가장 긴 공백(부하 세 번) | 131.3~675.8 ms | 475.5~996.3 ms |
| 클라이언트가 본 오류 | 8건, switch 한 번에 한 건 | 8건, switch 한 번에 한 건 |
| 확인 응답을 받고도 새 primary에 없는 쓰기 | 592277건 가운데 0건 | 60871건 가운데 0건 |
| 쓰는 클라이언트가 없을 때의 switch 네 번 | 1, 1, 3, 1 ms | 3, 88, 4, 100 ms |

switch 뒤에는 두 노드 모두 새 역할을 데이터 디렉터리에 적어 둡니다. 두 컨테이너를
재시작해도 되돌아가지 않았습니다(t02).

### 운영자 승인 후 승격

장애 중에는 복제 연결이 끊겨도 복제본을 자동 승격하지 않습니다.
애플리케이션 쓰기를 멈추고 이전 주 노드가 다시 쓰기를 받을 수 없도록
전원이나 독립된 관리 경로로 격리하세요. 운영 기록에 노드 ID와 증거를 남기세요.
작업 기록 번호는 운영자의 확인을 기록할 뿐 실제 격리를 수행하거나 검증하지 않습니다.

복제본에서 아래 두 명령을 **따로** 실행하세요. 첫 명령이 보여 주는
실행 ID, 복제 이력과 오프셋을 대조하고, 마지막 백업과 성공 응답 기록을 확인하세요.
손실 가능성을 수용할 수 없다면 중단하세요.

```sh
bin/valkeyduet promote --plan
```

같은 호스트와 사용자, 같은 옵션으로 5분 안에 한 번만 확인할 수 있습니다.
격리 증거와 승인한 요청을 확인하고 손실 위험을 수용할 때만 다음 블록을 실행하세요.
대화형 터미널에서 안내에 따라 코드를 입력한 뒤 공개해도 되는 기록 번호를 입력합니다.
확신할 수 없다면 Ctrl+C로 입력을 취소하고 쓰기를 중단한 상태로 유지하세요.

```sh
(
  if ! test -t 0
  then
    printf '%s\n' '대화형 터미널에서 실행하세요.' >&2
    exit 1
  fi
  printf '%s\n' '방금 검토한 계획의 일회용 코드를 입력하세요' >&2
  IFS= read -r CODE || exit 1
  test -n "$CODE" || exit 1
  printf '%s\n' '격리를 확인한 작업 기록 번호를 입력하세요' >&2
  IFS= read -r RECORD || exit 1
  test -n "$RECORD" || exit 1
  bin/valkeyduet promote --confirm "$CODE" --peer-fenced "$RECORD" --accept-data-loss
)
```

[복구 절차 및 업그레이드 주의 사항](docs/recovery.ko.md)을 읽고 기존 노드를
재가입시키세요. 양쪽 상태와 데이터, 성공 응답 기록을 대조한 뒤 쓰기를 재개하세요.

### rejoin

```text
$ bin/valkeyduet rejoin
this node: primary, Valkey 9.2.2, 99078 keys
the peer:  primary, Valkey 9.2.2, 99058 keys
The two histories cannot be lined up by position (this node loaded its data from disk after a restart).
Compared key by key: 50 keys exist only on this node, 0 keys differ, 30 keys exist only on the peer.
  only here     only-a:1
  only here     only-a:10
  only here     only-a:11
  only here     only-a:12
  only here     only-a:13
  only here     only-a:14
  only here     only-a:15
  only here     only-a:16
  only here     only-a:17
  only here     only-a:18
  ... (40 more; raise --limit to see them)
Becoming a replica replaces everything on this node with the peer's data.
Nothing changed. Run again with --yes to keep a snapshot of this node and rejoin.
```

`--yes`를 주면 노드가 스냅샷을
`/data/valkeyduet-backup/before-rejoin-<시각>-<임의값>.rdb`로 남긴 다음 상대를 따라갑니다.
자기 데이터는 상대 것으로 바뀝니다. 스냅샷을 만들기 전부터 상대를 따라갈 때까지 이
노드의 쓰기를 붙잡아 둡니다. 아직 이 노드에 접속하는 클라이언트는 기다리다가
`READONLY`를 받고, `rejoin`은 경고를 출력합니다. 그래도 노드부터 격리하십시오. 호스트마다 잰 세 경우(옛 primary를 죽였다가
다시 띄운 경우, 회선만 끊기고 옛 primary에 쓰기가 없었던 경우, 회선이 끊긴 동안
옛 primary에 20건을 쓴 경우) 모두 상대가 전체 사본을 보냈고(full resync), 버려진
키는 스냅샷에 들어 있었습니다(t04). 스냅샷은 평범한 Valkey RDB 파일입니다. 다시
합치는 일은 도구가 해 주지 않습니다.

## 확인 응답을 받은 쓰기는 얼마나 안전한가

어느 설정에서든 복제는 비동기입니다. 고를 수 있는 것은 replica가 없을 때
primary가 어떻게 하느냐입니다. 숫자는 모두 두 릴리스 실행의 t03, t06에서
나왔습니다. 「손실」은 클라이언트가 확인 응답을 받았는데 replica에 없는 쓰기입니다.

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| **기본값.** 회선이 멀쩡한 상태에서 primary를 죽임, 8번 실행 | 확인 응답 557902건 가운데 0건 손실 | 67114건 가운데 0건 |
| 회선이 끊기고 2초 뒤에 primary를 죽임 | 976건 가운데 417건 손실. 끊긴 뒤의 것 전부 | 654건 가운데 286건 |
| 같은 상황에서 쓰기마다 `WAIT 1 100` | 확인된 쓰기 손실 0건, 「확인되지 않음」 11건 | 손실 0건, 「확인되지 않음」 10건 |
| 회선 단절 20초, replica는 살아 있음 | primary가 4125건을 받음, 거부 없음 | 3078건을 받음, 거부 없음 |
| **`--require-replica`.** replica 정지, kill | 첫 거부까지 143 ms, 23 ms | 105 ms, 35 ms |
| 회선 단절, replica는 살아 있음 | 끊고 10520 ms 뒤에 첫 거부 | 9432 ms |
| 회선이 끊기고 15초 뒤에 primary를 죽임 | 2019건 손실(약 10.7초 분량), 그 뒤 848건은 거부 | 1482건 손실(약 11.1초), 그 뒤 532건 거부 |

미실측: `--require-replica`에서 회선이 멀쩡할 때나 끊기고 2초 뒤에 primary를
죽이는 경우, 기본값에서 15초 간격인 경우.

`--require-replica`는 `min-replicas-to-write 1`과 `min-replicas-max-lag 10`을
설정합니다. 최근 통신 여부를 검사하므로 최대 손실량을 보장할 수 없습니다. 한 노드가
죽으면 남은 노드는 설정한 기준을 넘긴 뒤 `NOREPLICAS Not enough good replicas to write.`로 쓰기를
거부합니다. 승격 뒤에도 복제본이 필요합니다. 복제본이 없는 상태에서의 쓰기 위험을
승인한 경우에만 [두 단계 모두에 `--solo`를 지정](docs/recovery.ko.md)하세요.

[단절 뒤에도 쓰기가 몇 건이나 더 성공할까요?](test/results/write-limit.md#한국어)
`--max-lag 1`에서 VM 두 대로 세 번 시험하니 A가 9건, 10건, 10건을 더 받았습니다.
그동안 B에는 새 키가 없었습니다. A가 살아 있어 연결 복구 뒤 모두 B에 도착했습니다.

특정 쓰기 한 건이 replica에 닿았는지 알아야 하는 클라이언트는 그 쓰기 뒤에
`WAIT 1 <ms>`를 보내고, 0이 돌아오면 「확인되지 않음」으로 다룹니다. 쓰기마다
`WAIT 1 100`을 붙였을 때, 두 호스트의 어느 실행에서도 확인된 쓰기를 잃지
않았습니다(t03). 회선이 끊긴 실행에서도 그랬습니다. 그 대신 클라이언트 하나의
속도가 x86_64 호스트에서 초당 14666~15004건에서 6528~6701건으로, arm64 호스트에서
1480~1666건에서 683~809건으로 떨어졌습니다.

회선이 멀쩡할 때의 결과는 한 대짜리 시험 장치가 보여 줄 수 있는 값입니다.
replica가 1 ms도 안 되는 거리에 있기 때문입니다. [VM 두 대 시험](docs/two-host-test.md)에서도
연결이 정상일 때 여섯 차례 강제 종료 후 확인한 키는 모두 남았습니다.
[100 kB 실험](test/results/acknowledgements.md)에서는 정상 연결 중에도 키가
누락됐습니다. 클라이언트의 응답 기록을 별도로 보관하세요.

## 영속성

주 노드가 빈 데이터나 이전 시점의 데이터로 시작하면 복제본까지 그 상태로
되돌아갈 수 있습니다. 복제본부터 시작하고 이력을 비교한 뒤 트래픽을 여세요.
두 역할 모두 `--restart no`를 사용합니다. 역할 파일이 사라지면 컨테이너의
재시작을 거부합니다.

| `--persistence` | 기존 주 노드를 다시 열 때 확인할 조건 | 남는 위험 |
|---|---|---|
| `aof`(기본값) | AOF 매니페스트와 로그 조각 검사 후 연결이 끊긴 복제본의 원본 주소를 대조 | 응답한 쓰기가 파일에 없을 수 있음 |
| `rdb` | 스냅샷 체크섬이 유효하고 복제 ID와 오프셋이 복제본과 일치해야 함 | 이력이 없거나 무해한 차이만 있어도 시작 차단 |
| `none` | 기존 주 노드 재시작 거부 | 프로세스가 정지하면 메모리 데이터 소실 |

현재 t07 실험에서 스냅샷에 1,000개, 복제본에 1,500개 키가 있을 때
재시작을 막아 복제본에 1,500개가 남았습니다. 정상 종료 후 RDB의 위치가
일치하면 재시작에 성공했습니다. [이전 버전 실험](docs/scenarios.md#t07-persistence-traps)에서는
복제본까지 과거 시점으로 돌아갔습니다. 빈 볼륨을 대체 주 노드로 시작하지 마세요.
남은 사본을 보존하고 [운영자 복구 절차](docs/recovery.ko.md)를 검토하세요.

재시작한 노드가 따라잡는 방식도 이 설정에 달려 있습니다. append-only 파일에서
데이터를 읽어 들인 노드는 그 뒤에 전체 사본이 필요했고(full resync), `rdb`에서
정상 종료한 노드는 멈춘 자리에서 이어 갔습니다(t07, t08). 데이터가 크면 몇 초와
전체 전송의 차이가 됩니다.

## 장애 시나리오

아래 표는 이전 버전의 측정 기록입니다. 현재는 t04와 t07에서 발견한
위험을 줄이기 위해 재시작 전에 역할과 저장소를 확인합니다.

`test/scenarios.sh`를 열마다 한 번 돌린 결과입니다. x86_64, rootless Podman에서
92건 통과, 실패 0건, 873초가 걸렸고, arm64, Docker에서 87건 통과, 실패 0건,
764초가 걸렸습니다(arm64에서는 t11의 systemd 부분을 건너뜁니다). 두 노드가 한
대 안의 컨테이너라서 시간에 실제 네트워크 지연이 들어 있지 않습니다. arm64
장비에서는 실행을 시작할 때 다른 컨테이너 14개가 돌고 있었습니다. x86_64 호스트는
가상 머신이고 그때 다른 컨테이너가 없었지만, 그 가상 머신이 올라간 물리 장비가
무엇을 하고 있었는지는 알 수 없습니다. x86_64에서 한 번 더 돌린 결과는 92건 통과,
실패 0건, 869초입니다. 숫자마다의 뜻과 두 호스트의 차이는
[docs/scenarios.md](docs/scenarios.md)에 있습니다.

| | 시나리오 | x86_64, Podman | arm64, Docker |
|---|---|---|---|
| t01 | 빈 쌍에서 `up`, primary와 replica | 1890 ms, 1664 ms | 1864 ms, 1759 ms |
| t01 | primary에 쓴 한 건이 replica에서 읽히기까지(50건) | 중앙값 0.13 ms(0.12~3.03) | 중앙값 1.28 ms(0.96~2.36) |
| t01 | primary에서 본 `status` 카나리아, 5회 | 0.4, 0.5, 0.5, 0.8, 0.4 ms | 1.4, 1.5, 1.6, 4.8, 2.0 ms |
| t01 | 200001개 키를 가진 primary에 빈 replica가 합류 | 1645 ms | 2099 ms |
| t01 | 200001개 키 `verify` | 2607 ms | 3316 ms |
| t02 | 클라이언트가 쓰는 중의 `switch`: 상대가 primary가 되기까지, 8회 | 82~613 ms | 101~995 ms |
| t02 | 전환 후 누락된 쓰기 | 592277건 가운데 0건 | 60871건 가운데 0건 |
| t03 | 부하 중에 primary를 SIGKILL, 회선 정상: replica에 없는 확인 응답 쓰기, 8번 실행 | 557902건 가운데 0건 | 67114건 가운데 0건 |
| t03 | primary가 회선을 잃고 2초 더 클라이언트를 받다가 죽음 | 확인 응답 976건 가운데 417건 없음 | 654건 가운데 286건 |
| t03 | 주 노드 중지 후 수동 승격(이전 버전) | 4082 ms, 대부분 죽은 상대의 응답을 기다린 시간 | 3548 ms |
| t04 | promote 뒤 옛 primary 복귀: primary 둘. 거기서 `rejoin --yes` | full resync, 965 ms 뒤 연결. 자기 키는 사라지고 스냅샷에 전부 있음 | full resync, 365 ms |
| t05 | 회선을 15초, 75초 끊고 그동안 쓰기. 회선 복구 뒤 replica가 다 받기까지 | 4383 ms(partial resync), 304 ms(partial resync) | 347 ms(partial resync), 948 ms(partial resync) |
| t05 | backlog 1mb에 끊긴 동안 3 MB를 쓴 경우 | full resync, 6718 ms | full resync, 729 ms |
| t06 | `--require-replica`: replica 정지, kill, 회선 단절 뒤 첫 쓰기 거부까지 | 143 ms, 23 ms, 10520 ms | 105 ms, 35 ms, 9432 ms |
| t07 | 영속성 함정(위 표), 지워진 데이터 디렉터리 거부 | 9개 확인 통과 | 9개 확인 통과 |
| t08 | replica 정지, 20000개 키 쓰기, replica 시작: 다 받기까지 | `aof` 1934 ms(full resync), `rdb` 57 ms(partial resync) | `aof` 1824 ms(full resync), `rdb` 38 ms(partial resync) |
| t09 | 13개 키에 일부러 만든 차이 8개를 `verify`가 찾는가 | 8개 모두 | 8개 모두 |
| t10 | 프로세스 목록, 컨테이너 정의, 로그에 비밀번호가 보이는가 | 133번 표본에서 없음 | 51번 표본에서 없음 |
| t11 | systemd가 돌리는 Quadlet 유닛 | 6개 확인 통과: 시작, 복제, `switch`, `verify` | 유닛 내용만 확인. 나머지는 건너뜀(Podman과 systemd 필요) |
| t12 | `bundle`과 `load`: 체크섬이 붙은 이미지 파일, 잘린 파일 거부 | 5개 확인 통과, 파일 131787264바이트 | 5개 확인 통과, 50994176바이트 |

## 실측 환경

**VM은 켜졌는데 Valkey는 멈춰 있습니다.** [Ubuntu 재부팅 시험](test/results/ubuntu/rolling-reboot.json)에서
기대한 동작입니다. 이 구성에서는 운영자가 직접 시작합니다. B를 재부팅한 뒤 유닛이
비활성 상태인지 확인하고 기존 복제본으로 시작했습니다. A도 같은 절차를 거쳐 원래
주 서버로 시작했습니다. 마지막 쓰기 뒤에는 양쪽에서 `v4`를 읽었습니다.

[통신을 끊었던 시험](test/results/ubuntu/two-guest.json)에서는 A가 `v2`를 받은 뒤에도 B에는
`v1`이 남아 있었습니다. 복제본이 조용해 보여도 앱에 성공으로 응답한 쓰기가 빠졌을 수 있습니다.

valkeyduet 0.1.0입니다. 한 줄이 한 번의 실행입니다. 로그의 머리줄은 시험이 직접
찍습니다.

| 시작(UTC) | 호스트 | 런타임 | Valkey | 돌린 것 | 결과 | 로그 |
|---|---|---|---|---|---|---|
| 2026-12-10T18:38:04Z | x86_64 가상 머신, Rocky Linux 9.8, 커널 5.14.0-687.10.1.el9_8.0.1, CPU 2개, SELinux enforcing | Podman 5.8.2, rootless | 서버 9.2.2, 이미지 `docker.io/valkey/valkey:9.2`, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01~t12 | 92건 통과, 실패 0건, 873초 | [scenarios](test/results/0.1.0-x86_64-podman-scenarios.log) |
| 2026-12-10T18:53:13Z | 같음 | 같음 | 같음 | 같음, 두 번째 실행 | 92건 통과, 실패 0건, 869초 | [scenarios, 2차](test/results/0.1.0-x86_64-podman-scenarios-run2.log) |
| 2026-12-10T19:08:09Z | 같음 | 같음 | 같음 | `test/hostdir.sh`(데이터를 호스트 디렉터리에, `:Z` 라벨) | 9 ok, 0 failed | [hostdir](test/results/0.1.0-x86_64-podman-hostdir.log) |
| 2026-12-10T19:08:32Z | 같음 | 같음 | 같음 | `test/walkthrough.sh` | 끝까지 실행 | [walkthrough](test/results/0.1.0-x86_64-podman-walkthrough.log) |
| 2026-12-10T19:09:16Z | 같음 | 같음 | 같음 | `test/offline.sh`(이미지를 지우고 `bundle` 파일에서 올림) | 7 ok, 0 failed | [offline](test/results/0.1.0-x86_64-podman-offline.log) |
| 2026-12-10T18:40:21Z | arm64, macOS 26.5.2(Darwin 25.5.0), CPU 10개 | Docker Desktop, 엔진 29.7.2, 커널 7.0.12-linuxkit인 리눅스 VM | 서버 9.2.2, 같은 태그, id `sha256:1789cb9924bd…`, linux/arm64 | `test/scenarios.sh`, t01~t12(t11의 systemd 부분은 건너뜀) | 87건 통과, 실패 0건, 764초 | [scenarios](test/results/0.1.0-arm64-docker-scenarios.log) |
| 2026-12-10T18:53:07Z | 같음 | 같음 | 같음 | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-arm64-docker-hostdir.log) |
| 2026-12-10T18:53:30Z | 같음 | 같음 | 같음 | `test/walkthrough.sh` | 끝까지 실행 | [walkthrough](test/results/0.1.0-arm64-docker-walkthrough.log) |
| 2026-12-10T18:54:15Z | 같음 | 같음 | 같음 | `test/offline.sh` | 7 ok, 0 failed | [offline](test/results/0.1.0-arm64-docker-offline.log) |
| 2026-12-10T19:37:39Z | CI, GitHub 제공 러너 `ubuntu-24.04`: Linux 7.0.0-1020-azure x86_64, Ubuntu 24.04.5 LTS, 2 CPUs | Docker, 엔진 28.0.4 | 서버 9.2.2, 같은 태그, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01~t12(t11의 systemd 부분은 건너뜀) | 87건 통과, 실패 0건, 806초 | [scenarios](test/results/0.1.0-ci-ubuntu-docker-scenarios.log) |
| 2026-12-10T19:51:07Z | 같음 | 같음 | 같음 | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-ci-ubuntu-docker-hostdir.log) |
| 2026-12-10T19:37:38Z | CI, 같은 이미지의 러너: Linux 7.0.0-1020-azure x86_64, Ubuntu 24.04.5 LTS, 2 CPUs | Podman 4.9.3, rootless | 서버 9.2.2, 같은 태그, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01~t12 | 92건 통과, 실패 0건, 800초 | [scenarios](test/results/0.1.0-ci-ubuntu-podman-scenarios.log) |
| 2026-12-10T19:51:04Z | 같음 | 같음 | 같음 | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-ci-ubuntu-podman-hostdir.log) |

두 호스트에서 그 태그를 받았을 때 같은 인덱스 digest
`sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91`가
나왔습니다(2026-12-10에 태그 `9.2.2`와 `9.2`가 이 digest를
가리켰습니다). 전체 id와 digest는 로그 머리줄에 있고, 앞선 실행까지 포함한 모든
로그의 목록은 [test/results/README.md](test/results/README.md)에 있습니다.

CI 네 줄은 `.github/workflows/ci.yml` 워크플로의 실행 한 번이고, 러너 이미지는
`ubuntu-24.04` 버전 20261129.29.1입니다. 그 로그의 머리줄에도 같은 인덱스 digest가
찍혔습니다. 같은 실행의 lint 작업이 시험 스크립트를 ShellCheck `warning` 등급으로
검사했고 경고가 없었습니다([기록](test/results/0.1.0-ci-ubuntu-notes.txt)). 그
작업은 ShellCheck의 버전을 찍지 않습니다.

자기 노드가 무엇을 돌리고 있는지는 다음으로 봅니다.

```text
$ bin/valkeyduet version
valkeyduet 0.1.0
python     3.9.25
runtime    podman version 5.8.2
container  vd-a
image      docker.io/valkey/valkey:9.2
image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
platform   linux/amd64
digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
server     Valkey 9.2.2
```

(x86_64 호스트의 출력입니다. digest의 앞 두 줄은 이미지를 받아 올 때 쓰인
값으로, 인덱스와 linux/amd64 이미지입니다. 셋째 줄은 시험 중에 같은 이미지를
`bundle` 파일에서 올린 뒤부터 Podman이 보여 준 값입니다. 받아 온 이미지와
파일에서 올린 이미지를 견줄 때는 digest가 아니라 image id를 보십시오.)

## 알려진 한계

- **기본 구성에는 자동 장애 조치도, 격리도 없습니다.** [배포 전 확인 사항](#배포-전-확인-사항)의 내용
  전부입니다. 선택 기능인 [중재 서버](docs/witness.ko.md)는 실험 단계이고, 모든 구성
  요소를 장비 한 대에 올려 시험한 결과만 있습니다.
  클라이언트는 [로드 밸런서](docs/routing.ko.md)를 거치거나 두 주소를 모두 시도해야
  primary를 따라갑니다. HAProxy와 keepalived 예시는 CI의 한 서버 안에서 실행했고,
  서버 두 대 사이에서는 시험하지 않았습니다.
- **primary가 멈추면 쓰기가 멈춥니다.** 사람이 replica를 올릴 때까지입니다.
- **`rejoin`은 버립니다.** 그 노드에만 있던 쓰기는 스냅샷에만 남습니다. 잰 모든
  경우에 rejoin은 전체 복사였고, 끊긴 동안 옛 primary에 쓰기가 없었을 때도
  그랬습니다.
- **회선을 암호화하지 않습니다.** 노드 사이 TLS가 없습니다. 전용 회선이나 터널을
  쓰십시오([SECURITY.md](SECURITY.md)).
- **`verify`는 모든 키를 읽습니다.** 키마다 다이제스트를 메모리에 보관하고 큰 스트림이나
  해시는 한 번에 처리하므로 다른 요청이 지연될 수 있습니다. 쓰기를 멈추고 운영 규모의
  복사본으로 먼저 시험하세요. `bin/valkeyduet verify --min-keys 1 --summary --json`은
  데이터가 있어야 통과하며 키 이름을 출력하지 않습니다. [재현 시험](test/results/verify-scope.md#한국어)
- **ACL 사용자와, 실행 중에 `CONFIG SET`으로 바꾼 설정은 복제되지 않고** 재시작
  뒤에 남지도 않습니다. 파일에 적어 두 노드에 `--extra-config`로 넘기십시오.
- **replica는 하나입니다.** primary에 replica가 둘 이상이면 `switch`가
  거부합니다.
- **`bundle`은 실행한 장비의 프로세서 종류에 맞는 이미지를 저장합니다.** arm64
  에서 만든 파일에는 linux/arm64 이미지가 들어 있고, x86_64 서버에 필요한 것은
  그 이미지가 아닙니다. `load`는 이미지의 플랫폼을 호스트와 견주어 다르면
  경고합니다. 다만 두 프로세서 종류 사이로 파일을 옮겨 본 적이 없어서 그 경고는
  미실측입니다. Docker가 만든 파일을 Podman에 올리는 경우와 그 반대도
  미실측입니다.
- **추가 검증이 필요한 범위**는 전원 차단, macOS의 Podman, arm64의
  Quadlet, Valkey 9.2.2 이외의 버전, Redis, 더 큰 데이터, TLS와 시계 차이입니다.
  [시험 범위](docs/two-host-test.md)를 참고하십시오.

## 개발

```sh
make lint                   # 도구와 스크립트의 문법. shellcheck 가 있으면 그것도
make test                   # 모든 시나리오. 두 시험 호스트에서 13~15분
make test T="t01 t02"       # 일부만
make routing                # HAProxy, keepalived, systemd 예시. 이 프로그램들과 Linux가 필요합니다
make witness                # 중재 서버를 둔 자동 절체. 옵션은 test/witness.sh 첫머리에 있습니다
make clean                  # 목록에서 ID를 확인한 후 make clean RUN=<실행-ID> 사용
```

나머지 검사는 직접 실행합니다. `test/hostdir.sh`, `test/walkthrough.sh`, 그리고
테스트 전용 태그를 지웠다가 파일에서 복원하는 `test/offline.sh`입니다.
기존 Valkey 이미지와 태그는 보존합니다. CI는 pull request마다 `make lint STRICT=1`(ShellCheck 포함),
`test/scenarios.sh`, `test/hostdir.sh`를 돌리고, 두 스크립트는 Docker와 Podman
으로 한 번씩 돕니다. `routing` 작업은 `test/routing.sh`를 돌립니다. HAProxy 부분은
두 런타임 모두에서, 나머지는 Docker에서만 실행합니다. 규칙은 [CONTRIBUTING.md](CONTRIBUTING.md)에 있습니다.

## 관련 프로젝트

서비스 노드는 두 대입니다. 기본 구성에는 자동 승격이 없습니다. 쓰기 역할을 바꿀 때는 기존 쓰기 경로가 차단됐는지 먼저 확인하세요.

[두 VM 시험 결과](test/results/operations.md) · [주 VM 정지와 수동 복구 시험](test/results/manual-recovery.md#한국어) · [만료된 승인 거부와 재합류 시험](test/results/approval-expiry.md#한국어)

[백업 복원 실험](https://fjvbn2003.github.io/duet-lab/recovery.html?engine=valkey&lang=ko) · [기존 방식과 비교](https://fjvbn2003.github.io/duet-lab/compare.html?tool=valkeyduet&lang=ko) · [도구 안내](https://fjvbn2003.github.io/duet-lab/tools.html?tool=valkeyduet&lang=ko) · [복구 사례 12개](https://fjvbn2003.github.io/duet-lab/cases/ko/)

같은 시리즈의 두 노드 도구: [pgduet](https://github.com/fjvbn2003/pgduet/blob/main/README.ko.md) (PostgreSQL) · [mariaduet](https://github.com/fjvbn2003/mariaduet/blob/main/README.ko.md) (MariaDB) · [clickduet](https://github.com/fjvbn2003/clickduet/blob/main/README.ko.md) (ClickHouse) · [etcdduet](https://github.com/fjvbn2003/etcdduet/blob/main/README.ko.md) (etcd) · [weedduet](https://github.com/fjvbn2003/weedduet/blob/main/README.ko.md) (SeaweedFS) · [sqliteduet](https://github.com/fjvbn2003/sqliteduet/blob/main/README.ko.md) (SQLite) · [couchduet](https://github.com/fjvbn2003/couchduet/blob/main/README.ko.md) (CouchDB) · [natsduet](https://github.com/fjvbn2003/natsduet/blob/main/README.ko.md) (NATS JetStream) · [s3duet](https://github.com/fjvbn2003/s3duet/blob/main/README.ko.md) (S3) · [ociduet](https://github.com/fjvbn2003/ociduet/blob/main/README.ko.md) (OCI 이미지) · [gitduet](https://github.com/fjvbn2003/gitduet/blob/main/README.ko.md) (Git). [Duet Lab](https://github.com/fjvbn2003/duet-lab/blob/main/README.ko.md)에서 전체 도구를 비교하고 오프라인 묶음을 받을 수 있습니다.

[문제 제보와 시험 결과 공유](https://github.com/fjvbn2003/valkeyduet/issues/new/choose) · [브랜치 전략](BRANCHING.md#한국어) · [비공개 보안 제보](SECURITY.md)
