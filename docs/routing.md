# Sending clients to the current primary

[한국어](routing.ko.md) · [Monitoring](operations.md) · [Manual recovery](recovery.md) · [Overview](../README.md)

`valkeyduet serve` answers HTTP health checks with the role of one node. A load
balancer that asks both nodes follows a planned `switch` or a manual `promote`
without a new configuration. `serve` only reads. It never promotes a node,
redirects a client or changes a setting.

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
| `local_unavailable` | The last probe of this node failed. |
| `local_stale` | No probe finished within `--stale-after`. |
| `split_brain` | Both nodes are primaries and see each other. Both answer 503. [Choose one](recovery.md). |
| `writes_blocked` | Valkey refuses writes (failed save, `maxmemory`, missing replica) or holds them (`CLIENT PAUSE`). |
| `local_only` | A node opened with `up --for-rejoin`. |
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
| `--stale-after S` | 10 | An older answer counts as none. Measured on the monotonic clock. |
| `--max-lag-bytes N` | no limit | For `/replica` and `/health`. |

One probe is one `valkey-cli` in the container. Requests read the last result
and never start a probe. A probe that hangs is ended inside the container too.

## As a systemd user unit

`~/.config/systemd/user/valkeyduet-serve.service`, with your own path and address:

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
start the node.

## HAProxy

> Not run yet. HAProxy was not installed where `serve` was tested. Check the
> file with `haproxy -c -f haproxy.cfg` and rehearse a switch before you use it.

```text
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
- Do not mark a server as `backup`. HAProxy would then count one server when both
  say "primary", and the `reject` line would not work.
- When the replica is down the read port has no server. Send the application to
  the write port, or let it fail.

## keepalived

> Not run yet, for the same reason.

keepalived moves an address between the two servers. Write the same file on both
and change `unicast_src_ip` and `unicast_peer`.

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
`test/test_serve.py` covers every reason above without a container. The
configurations for HAProxy, keepalived and systemd have not been run.
