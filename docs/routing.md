# Sending clients to the current primary

[한국어](routing.ko.md) · [Monitoring](operations.md) · [Manual recovery](recovery.md) · [Overview](../README.md)

`valkeyduet serve` answers HTTP health checks with the role of one node. A load
balancer that asks both nodes follows a planned `switch` or a manual `promote`
without a new configuration. `serve` only reads. It never promotes a node,
redirects a client or changes a setting.

## Keeping writes closed after both servers recover

The [HAProxy example below](#haproxy) follows the reported roles. If you
require a separate decision before resuming traffic, start with the
[Duet Lab approval exercise](https://github.com/fjvbn2003/duet-lab/blob/957ee88004d012a9788ded8b22fd4506c4ae1f8b/examples/approved_route/README.md). Only A can receive traffic. A failed
check closes client sessions and never redirects them to B. The route stays
`HELD` after both servers recover until an operator approves it.

The exercise expects `/primary` on A, `/replica` on B and both `/health` checks to pass.
Compare the keys and values the application acknowledged with the data on B.
Confirm isolation of the former primary separately.

Prepare HAProxy 3.2.31 with Lua 5.4.9 as shown in the exercise. From the
Duet Lab checkout, simulate the responses locally. Verify that a 61-second-old
review number fails and that the open session ends on a fault. The second
command prints a configuration with example addresses.

```sh
python3 -B examples/approved_route/rehearse.py valkeyduet A --expiry
python3 -B examples/approved_route/config.py valkeyduet A --a 192.0.2.11 --b 192.0.2.12
```

Maintenance on either server interrupts this route. Block clients that
can bypass the proxy separately.

## Routing is not fencing

> - **Isolate the old primary before you promote**, as
>   [recovery.md](recovery.md) says. After a promote, two servers that cannot see
>   each other can both answer 200 on `/primary`. Each one is a primary and
>   neither can know about the other.
> - A 503 stops new connections at the balancer. A client that knows the
>   server's address can still write there.
> - **Sessions that are already open stay open** until something closes them.
>   The balancer has to do that (`on-marked-down shutdown-sessions` in HAProxy).
> - An answer is about `--interval` old. If the probe of this node hangs, the
>   last answer stays until the probe gives up, and never longer than
>   `--stale-after`. After a `switch` both servers can answer 200
>   for a moment. The old primary then refuses writes with `READONLY`, so
>   nothing is written twice.

## Start it

Run one `serve` on each server, as the account that started the node.

```sh
bin/valkeyduet serve                              # answers on 127.0.0.1:8009
bin/valkeyduet serve --listen 192.0.2.11:8009     # for a balancer on another host
curl -i http://127.0.0.1:8009/primary
```

There is no login and no TLS. Anyone who reaches the port can read the roles.
Use loopback or a private address and let the firewall admit the balancer only.
An IPv6 address goes in brackets, `--listen '[::1]:8009'`.

| Path | 200 when | Otherwise |
| --- | --- | --- |
| `/primary` | This node is the primary, answered recently, accepts writes, and the peer is not seen as a primary too. | 503 |
| `/replica` | This node is a replica with its link up, fully loaded and within `--max-lag-bytes`. | 503 |
| `/health` | The pair passes the same checks as `valkeyduet check`. For alerts, not for routing. | 503 |
| `/state` | Always. JSON with roles, lag, the age of each answer and all reasons. | |

`GET`, `HEAD` and `OPTIONS` get the same status. Another path is 404, another
method 405, a request above 8 KiB 431, and one that takes longer than 5 s 408.
At most 64 connections are open at a time. More are closed at once.

A 503 names its reasons in the body and in `/state`.

| Reason | Meaning |
| --- | --- |
| `not_primary`, `not_replica` | The node has the other role. |
| `local_unavailable` | The last probe of this node failed. A lost probe is repeated once, at once. |
| `local_stale` | No probe finished within `--stale-after`. |
| `split_brain` | Both nodes are primaries and see each other. Both answer 503. [Choose one](recovery.md). |
| `writes_blocked` | Valkey refuses writes (failed save, `maxmemory`, missing replica) or holds them (`CLIENT PAUSE`). |
| `local_only` | A node opened with `up --for-rejoin`. From the [agent](witness.md#what-the-agent-answers) of a witness: closed to clients. |
| `under_witness` | A node started with `up --witness`. Ask its [agent](witness.md) instead. |
| `synchronizing`, `link_down`, `no_primary`, `replication_id_mismatch` | The replica does not follow the peer. |
| `lag_exceeded`, `lag_unknown` | With `--max-lag-bytes`: too far behind, or the primary did not answer. |
| `node_identity` | The peer address leads back to this node. |

If the peer does not answer, `/primary` stays 200. Otherwise the loss of the
replica would stop writes. A peer that was seen as a primary counts as one until
its answer is older than `--stale-after`, so a promoted node can need that long
to open after the old primary's last answer.

A primary that refuses writes gets no clients from the balancer at all, not even
for reads or `DEL`, and the balancer closes the open sessions. Watch the disk and
`maxmemory` with `check` before that happens. Free memory over a direct
connection, such as `valkeyduet cli`.

| Option | Default | |
| --- | --- | --- |
| `--listen HOST:PORT` | `127.0.0.1:8009` | |
| `--interval S` | 2 | Seconds between probes of each node. |
| `--stale-after S` | 10 | An older answer counts as none. At least twice `--interval` and at least 1 s above it, at most 300. Measured on the monotonic clock. |
| `--max-lag-bytes N` | no limit | For `/replica` and `/health`. |

One probe is one `valkey-cli` in the container. Requests read the last result
and never start a probe. A probe that hangs is ended inside the container too.

A probe can be lost while the node is fine, for example when its client is
killed. The node then answers 503 only until the repeated probe has ended, and
200 again only on that new answer. A node that is down gets its 503 from the
first lost probe. If the repeated probe is lost too, the next one waits for the
next interval.

An answer keeps getting older until the next probe has ended. Raise
`--stale-after` where one probe takes longer than `--interval`, or a healthy
node answers `local_stale` now and then.

## As a systemd user unit

Copy [valkeyduet-serve.service](../examples/routing/valkeyduet-serve.service) to
`~/.config/systemd/user/` and put in your own path and address.

Run in CI with systemd 255. It answered 503 without a node and 200 once the node
was up. After a SIGKILL it answered again 2.3 s later ([log](../test/results/routing-ci-ubuntu-systemd.log)).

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
journalctl --user -u valkeyduet-serve     # one line each time an answer changes
```

This unit may start at boot. It answers 503 until the node runs, and it does not
start the node. With Docker on a server that also has Podman, add
`Environment=VALKEYDUET_RUNTIME=docker` under `[Service]`.

## HAProxy

> This example can resume traffic without a separate approval.
> To require one, use the [single-destination exercise](#keeping-writes-closed-after-both-servers-recover).

The file is [haproxy.cfg](../examples/routing/haproxy.cfg).

Run in CI with HAProxy 2.8.30 between a client and two nodes on one machine
([what was tested](#what-was-tested)). Check your own copy with
`haproxy -c -f haproxy.cfg` and rehearse a switch before you use it.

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

- Bind it where the applications run, or on an address only they can reach.
- `on-marked-down shutdown-sessions` closes the sessions to the old primary. A
  client whose write was under way has to treat it as unknown and check.
- Keep `fall 2` or more. One lost probe of a healthy primary is a short 503, and
  with `fall 1` that is enough to close all sessions.
- Do not mark a server as `backup`. HAProxy would then count one server when both
  say "primary", and the `reject` line would not work.
- The `reject` line stops new connections only. With two primaries both servers
  stay up, so a session that was already open keeps writing to the old one.
- When the replica is down the read port has no server. Send the application to
  the write port, or let it fail. When the primary is down the read port has no
  server either, because `/replica` is 503 while the link is down.

## keepalived

Run in CI with keepalived 2.2.8 in two network namespaces of one machine, with a
stand-in for `/primary` ([what was tested](#what-was-tested)).

keepalived moves an address between the two servers. Put
[keepalived.conf](../examples/routing/keepalived.conf) on both. On the second
server, exchange the addresses in `unicast_src_ip` and `unicast_peer`.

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

- The script has no `weight`, so a server that fails it gives up the address.
  Both start as `BACKUP` with `nopreempt`, so a returning server does not take
  the address back.
- keepalived does not close sessions. A client connected through the address
  waits for its own timeout after a move. Set timeouts and TCP keepalive there,
  or put HAProxy behind the address.
- It cannot see a split brain either. Two servers that lost each other and are
  both primaries both take the address.
- `--publish 192.0.2.11:6379:6379` does not answer on 192.0.2.10. Let HAProxy
  listen on that address, or publish on an address that covers it and restrict
  the port in the firewall.

## What was tested

`t15` in `test/scenarios.sh` runs two `serve` processes with `--interval 0.5`
against two real nodes. The answers followed a switch, refused writes, a frozen
primary, a stopped primary and a manual promote.
[The log of one run](../test/results/routing-arm64-docker.log) has the times.
A second `serve` with the default interval lost one probe of the primary, three
times. `/primary` was away from 200 for 102 to 121 ms, asked every 50 ms, in
[a later run](../test/results/lost-probe-arm64-docker.log) on one arm64 machine.
Before the probe was repeated it was
[2057 to 2123 ms](../test/results/lost-probe-before-arm64-docker.log).
`test/test_serve.py` covers every reason above without a container.

`test/routing.sh` runs the three files as they are shipped and replaces only
addresses, ports, paths and the container name.

All three passed in CI on Ubuntu 24.04. Each step ran once per runtime, on one
machine and never between two servers.

| Step | Docker 28.0.4 | Podman 4.9.3 |
| --- | --- | --- |
| HAProxy, `switch`: time without an accepted write | 3.2 s | 4.8 s |
| HAProxy, `switch`: the open session to the old primary is closed after | 3.3 s | 5.3 s |
| HAProxy, primary stopped, the other one promoted by the script: time without an accepted write | 21.7 s | 21.6 s |
| HAProxy, two primaries that cannot see each other: new writes accepted in 10 s | 0 of 494 | 0 of 490 |

Logs: [HAProxy with Docker](../test/results/routing-ci-ubuntu-haproxy-docker.log),
[HAProxy with Podman](../test/results/routing-ci-ubuntu-haproxy-podman.log),
[keepalived](../test/results/routing-ci-ubuntu-keepalived.log), [systemd](../test/results/routing-ci-ubuntu-systemd.log).

- Most of the time after a `switch` is HAProxy's own: two failed checks, 2 s
  apart. The switch command took 0.6 and 1.0 s.
- The promote time says nothing about a real outage. For about 10 s the script
  only checked that HAProxy refuses, and for another 10 s it waited for the lost
  link, planned and promoted. A person needs longer.
- With two primaries, a session that was opened before the promotion still wrote
  to the old one. It was closed 3 to 5 s after the link came back.
- keepalived moved the address 3.9 s after the answers changed. For 0.6 s of
  that no side had it. While the two sides could not reach each other and both
  answered 200, both had it.

```sh
test/routing.sh                  # all three parts, needs Linux
test/routing.sh haproxy          # one part
```

A part whose program is missing is skipped, and the script then ends with
status 77. Without HAProxy the first part still checks what `serve` tells a
balancer in each step. The keepalived part needs root or `sudo` without a
password. The systemd part writes a unit with a name of its own to
`~/.config/systemd/user/` and removes it at the end.
