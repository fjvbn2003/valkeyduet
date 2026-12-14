# What survived a primary stop on two hosts?

On 14 December 2026 (UTC) two Rocky Linux 9.8 guests on separate KubeVirt
worker nodes ran Valkey with published ports and private, persistent volumes.
Each guest had four vCPUs, 5 GiB RAM, Python 3.9.25 and rootless Podman 5.8.2
on x86_64. Five pings averaged 1.299 ms. Each transition happened during
writes to the current primary. The replication link was up before each stop.

| Event | Runs | Acknowledged keys | Missing on the peer |
| --- | ---: | ---: | ---: |
| Planned switch, once each way | 2 | 62,399 | 0 |
| SIGKILL, SET returned OK | 3 | 47,323 | 0 |
| SIGKILL, SET returned OK and WAIT 1 100 returned 1 | 3 | 4,104 | 0 |

[Per-run counts, RTT and CLI SHA-256](../test/results/transitions.json) ·
[Separate silent partition](../test/results/operations.md) ·
[Loss with a broken replication link](scenarios.md)

Both planned switches used partial resynchronization. Every unplanned stop
included a promotion preview, a manual promotion after fencing the old writer,
a test write, detection of two primaries on restart, a rejoin preview and a
confirmed rejoin. The pre-rejoin RDB passed `valkey-check-rdb` and had mode
0600 in each case. Both health checks and the final data comparisons passed.

**Zero missing in these runs cannot bound data loss.** The last request on
the broken connection can have an unknown outcome. The client counts only
acknowledgements it saw, and the key-presence check happens after the stop.
Stopping a container leaves the host and storage alive. Link failure before
a stop, a loaded WAN, disk loss and a power failure can give different results.

## Repeat the experiment

Use two disposable Linux hosts with independent storage on a private link.
Restrict client access to the test harness. The deliberate dual-primary
window must be isolated from application writers. Keep a controller outside
the two guests. Follow the [two-server setup](../examples/README.md) with
the same image, matching secret and a distinct advertised address for each
server. Publish each private address on TCP 6379. Enable user lingering if
you run rootless Podman over SSH.

Use a unique name of the form `vd-guest-ID` on both guests. The helper in
`test/probe.py` adds the `vd-` prefix. For each run choose a fresh key prefix
and acknowledgement file. With both checks healthy and `verify` successful,
run the following on the writer, substituting the suffix you chose.

```sh
export VALKEYDUET_RUNTIME=podman
python3 test/probe.py load --node guest-ID --out round1.ack \
  --prefix round1: --seconds 14 --stop-on-error --wait-ms 0
```

1. During the load, run `switch --name vd-guest-ID` on the primary.
   The recorded run began the switch after two seconds.
2. When the writer exits, transfer the acknowledgement file to the other
   host. Run `VALKEYDUET_RUNTIME=podman python3 test/probe.py present guest-ID round1: round1.ack`
   there. This counts key presence. Check values separately with
   `verify --name vd-guest-ID --wait 30`. Check both roles with `check --json`.
   Switch back with a new prefix and file.
3. Repeat the load with `--wait-ms 0` or `--wait-ms 100`. Instead of
   switching, kill only the disposable writer container with SIGKILL
   during the first two seconds. Confirm that the container has stopped
   and cannot restart. Count keys on the surviving replica before promoting.
4. Confirm the replication link is down and the former writer is
   independently fenced. Run `promote --plan` on the replica and inspect
   the position. Complete the [confirmation steps](recovery.md) using the
   same name. Write a test marker. Keep application clients fenced.

5. Using the same volume and settings, [open the old primary on
   loopback](recovery.md#bringing-back-the-old-primary). Expect `split_brain`
   in `check --json`. Preview `rejoin` there and confirm that both primaries
   remain visible. With the winner chosen, run `rejoin --yes` on the old
   writer, validate the saved RDB and confirm that the marker appears there.
   Check roles, run `verify` and record counts before the next round.
   Recreate a normal replica and confirm both health checks before any
   further role changes.

Pass the same `--name` on every CLI invocation. The recorded six stops
alternated A and B with WAIT timeouts 0, 100, 0, 100, 100 and 0 ms.
See [operating limits](operations.md) before adapting this exercise.

## Is the port open?

After startup test both directions from the other guest, substituting
the private address and port published on the destination.

```sh
timeout 3 bash -c '</dev/tcp/192.0.2.11/6379' && echo open
```

A successful TCP connection tests reachability only. Follow it with
`check --json` on each side. If it fails, check the address bound by the
runtime, host firewall rules and the VM network policy. Keep the port
restricted to trusted peers. A refused connection and a timeout can have
different causes, including a missing listener or dropped packets.
