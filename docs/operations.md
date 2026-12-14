# Operating valkeyduet

[Operator approval and recovery](recovery.md)

[Rolling reboot on two guests](../test/results/operations.md#rolling-reboot) · [Observations](../test/results/rolling-reboot.json)

[한국어](operations.ko.md) · [Quick start](../README.md#quick-start) · [Security](../SECURITY.md)

## Is replication healthy?

Run as the account that started the node. Examples use the default container and configuration. If customized, pass the same `--name` options as at setup.

```sh
bin/valkeyduet check --json --timeout 5
bin/valkeyduet check --prometheus --max-lag-bytes 1048576
```

`check` reads existing state. Use `status` when an actual test write is acceptable. Run `verify` separately to compare data. It can be expensive. Plan for a quiet interval.

| Signal | Interpretation |
| --- | --- |
| Exit 0 | The probe passed with the chosen threshold. |
| Exit 1 | Inspect the fault list. A valid degraded report is useful monitoring data. |
| Other exit, missing or invalid report | Treat monitoring as failed and inspect the configuration, permissions and runtime. |
| JSON schema 1 | `tool`, `healthy`, `nodes` (`local`, `peer`), `reasons` and numeric `metrics`. Missing measurements are unknown. |
| Prometheus | `duet_healthy{tool="valkeyduet"}` is 1 or 0. `duet_node_up` records probe responses. `duet_fault` appears only for active reasons. Tool measurements start with `duet_valkeyduet_`. |

The threshold above is an example. `--timeout` accepts 1 to 999 seconds per probe, default 5. Use a separate deadline for the whole command. A missing response can also mean that the probe lacks access.

The two INFO responses must identify different processes, one primary, one replica and a matching replication history. The check looks for an online replica, link loss, synchronization, active failover and writes blocked by a replica requirement.

- `local_primary` is 1 when the inspected node is primary and 0 when it is the replica.
- `lag_bytes` is the primary offset minus the replica offset, floored at zero. Polls are close in time and can straddle a write. No ceiling is imposed by default.
- A live link can take a replication timeout to notice a partition. The probe cannot prove a particular acknowledged write was durable.

## Collect from a scheduler

With [Duet Lab](https://github.com/fjvbn2003/duet-lab) checked out alongside this repository, run the following once a minute as the same operator. Use a private writable directory already configured in node_exporter and readable by the exporter.

```sh
../duet-lab/duet-lab collect --pair west --directory /var/lib/node_exporter/textfile_collector \
  bin/valkeyduet --max-lag-bytes 1048576
```

[Collector setup and alert rules](https://github.com/fjvbn2003/duet-lab/tree/main/monitoring) cover failed probes, missing files and stale samples. Treat an alert as a request to investigate. Never automate a role change or repair from this signal.

## Recovery checklist

The CLI locks local lifecycle operations by OS account and container name. Independent hosts or other accounts can still issue competing commands. Coordinate across sites before acting. Retain independent backups and record both nodes' roles and the last application writes you can confirm.

1. On link loss, compare both roles and replication IDs. If **both are primary**, block application traffic to the old primary at the infrastructure layer. Preserve both copies and the acknowledgement log. A failed administrator login can coexist with a working replication socket.
2. For planned maintenance on a healthy pair, use `switch`. If contact is lost during the switch, establish actual roles and persistence on both hosts before sending more writes.
3. After a failure, isolate the previous writer first. On the replica, `promote --plan` shows the proposed recovery and the risk. Even a small offset gap can contain an important write. A manual promotion can discard acknowledged writes. Never let a restarted old primary accept traffic.
4. [Open the former primary on loopback](recovery.md#bringing-back-the-old-primary) and run `rejoin` without confirmation. Review keys and the chosen primary. With `--yes`, a new snapshot must complete and pass `valkey-check-rdb` before the node follows the peer. Keep a separate copy off the machine and recover business records manually. The snapshot can contain all user data.

```sh
bin/valkeyduet check --json
bin/valkeyduet rejoin             # preview on the returning node
bin/valkeyduet verify --wait 60   # after a reviewed rejoin
```

Snapshots are under `/data/valkeyduet-backup/` in the data volume. A loading or synchronizing replica cannot be promoted by the normal command. A local lock cannot stop the old primary from returning.

## Rehearse first

Run `./duet-lab run valkey --report report.html` inside [Duet Lab](https://github.com/fjvbn2003/duet-lab) to see a disposable pair disconnect, disagree and converge. This rehearsal creates its own Docker containers and uses no production addresses.

## Stopping and restarting a node

`down` checks the name and container layout, stops by ID and only removes a
stopped container. It accepts an absent container. A failed runtime query
or an unconfirmed stop returns an error. Do not move traffic on the strength
of a failed stop. Isolate existing writers and check the runtime and service
manager before continuing.

Use `systemctl --user` for systemd-managed services. Coordinate restarts
with the service manager so it cannot recreate a container while the CLI is
working on it. Run `systemctl --user daemon-reload` after replacing a unit.

A missing role file can leave a managed container repeatedly exiting.
Even an `exited` status may be temporary under a restart policy. `down`
explicitly stops such a container and rechecks its full ID. Stop any
external supervisor first. If shutdown cannot be confirmed, leave the
volumes alone and investigate before starting a replacement.
