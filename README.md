# valkeyduet

[한국어](README.ko.md) · [Illustrated drill](#only-64-of-128-keys-made-it-to-b) · [Quick start](#quick-start) · [Monitoring and recovery](docs/operations.md) · [Load balancers](docs/routing.md) · [Wiki](https://github.com/fjvbn2003/valkeyduet/wiki) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [![CI](https://github.com/fjvbn2003/valkeyduet/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fjvbn2003/valkeyduet/actions/workflows/ci.yml)

**Move writes between two Valkey servers on your terms.** Use a planned
`switch` for maintenance, inspect the risk before a manual `promote`,
and compare the keys at risk before the old primary rejoins.
One primary and one replica run on Podman or Docker. By default there is no
Sentinel, third voter or automatic failover.

[128 successful SETs, only 64 keys on B](https://fjvbn2003.github.io/duet-lab/cases/valkeyduet.html). We cut replication and stopped A. Keep B read-only if you cannot isolate A. A recent heartbeat cannot tell you how many writes survived. [Replay the outage](https://fjvbn2003.github.io/duet-lab/?engine=valkey).

## A stale read on the replica

On `main`, choose **Code → Download ZIP**. Open the extracted `valkeyduet-main` directory or the root of your clone.

In a [separate trial](test/results/two-guest.json), we cut the link between two VMs and wrote `v2` to A. Use Python 3.9+ to replay both reads of one Valkey key at each step. This example never contacts a server or changes settings.

```sh
python3 -I -B test/replay.py
```

Expected output

```text
valkeyduet  recorded trial
connected  A=v1  B=v1  check passed
partitioned  A=v2  B=v1  peer_unavailable
reconnected  A=v2  B=v2  check passed
```

The final GET returned `v2` on both hosts for this one key. Other writes need their own checks. Keep B read-only until an operator has isolated A and accounted for the writes.

### Only 64 of 128 keys made it to B

[![The isolated copy of A has 128 keys. B contains only the first 64.](docs/recovery.svg)](https://fjvbn2003.github.io/duet-lab/flow.html?tool=valkeyduet&lang=en&step=1)

We logged 128 successful SETs, then stopped A. B held only the first 64 keys, written before we cut the link. A copy of A’s volume, opened in isolation, held all 128. We kept B read-only while comparing the two.

[Interactive walkthrough](https://fjvbn2003.github.io/duet-lab/flow.html?tool=valkeyduet&lang=en&step=1) · [Watch the GIF](https://fjvbn2003.github.io/duet-lab/animations/valkeyduet.gif) · [Recovery checklist](https://github.com/fjvbn2003/duet-lab/wiki/Recovery-decisions)

## Before you deploy

> **Keep the replica read-only until an operator approves recovery.**
> An unreachable primary may still be serving clients. This pair never
> promotes a replica automatically. Fence the old writer and reconcile
> acknowledged requests before [manual recovery](docs/recovery.md).
>
> - **The primary can acknowledge writes before they reach the replica.**
>   In t03 we cut the replication link, kept writing for 2 s and stopped
>   the primary. The replicas lacked 417 of 976 and 286 of 654 acknowledged
>   writes on the two hosts. These were all the writes after the cut.
>   With `--require-replica` and 15 s before the stop, the gaps were
>   2,019 and 1,482 acknowledged writes.
> - **A healthy link alone is inconclusive.** With the link up, eight stops
>   per host left no gaps among 557,902 and 67,114 acknowledged writes.
>   Six [stops across two VMs](docs/two-host-test.md) also left all keys
>   intact. In a [test with 100 kB values in batches of 50](test/results/acknowledgements.md),
>   **9 of 3,100 acknowledged keys were missing** while the link was up.
> - **Keep the former primary isolated.** A saved primary now checks its
>   replica before starting. This cannot fence an existing process or an
>   older installation. [Open the returning copy on container loopback](docs/recovery.md#bringing-back-the-old-primary)
>   to review its keys. Rejoining saves a snapshot before replacing its data.

> - **Redirect clients explicitly.** Configure both addresses in the app
>   or let a load balancer query [`valkeyduet serve`](docs/routing.md).
>   Direct connections may remain open after a routing change.
>
> The experimental [witness configuration](docs/witness.md) needs a third
> host. Leave it disabled for this two-node recovery procedure.

valkeyduet is one Python file (standard library only) that

- starts the container with the settings a pair needs, or writes a Podman
  Quadlet unit for it (`up`, `quadlet`),
- tells you who is primary, whether the replica is following, how far behind
  it is, whether writes are accepted, how long one takes to arrive, and which
  Valkey version each node runs (`status`),
- answers HTTP role checks, so that HAProxy, keepalived or another load
  balancer follows the primary (`serve`),
- checks the roles and replication link before a planned switchover (`switch`),
- makes the replica the primary when the primary is gone, after telling you
  what that can cost (`promote`),
- turns a returned old primary into a replica, after showing what only it has
  and keeping a snapshot of it (`rejoin`),
- compares the two data sets key by key (`verify`),
- carries the Valkey image to a server that cannot pull it (`bundle`, `load`),
- prints the versions of everything involved: the tool, the runtime, the
  image and its digest, the server (`version`).

[Two servers, step by step](examples/README.md) · [Design notes](docs/design.md) · [Measured scenarios](docs/scenarios.md) · [Changelog](CHANGELOG.md)

Status: experimental (0.1.0; [changelog](CHANGELOG.md)). Measured with Valkey
9.2.2 on two hosts, each time with the two nodes as containers on one
machine: rootless Podman 5.8.2 on Rocky Linux 9.8 (x86_64), and Docker 29.7.2
on macOS (arm64, Docker Desktop). The scenarios also run in this repository's
CI, on a GitHub-hosted Ubuntu runner with Docker and with rootless Podman.
The exact versions, image digests and logs are under
[Tested with](#tested-with). A [separate two-VM run](docs/two-host-test.md) covered
switches in both directions under load, six primary stops, dual-primary
detection and rejoining with a checked snapshot. Released under the
[MIT No Attribution](LICENSE) license.

## Why not Sentinel, or Valkey Cluster?

We tested whether one of two Sentinels could authorize a failover.
The write-loss experiments ran separately without Sentinel. We did not
deploy a Valkey Cluster.

- **Sentinel** separates detection from authorization. The
  [configured quorum](https://valkey.io/topics/sentinel/) sets how many
  Sentinels must report a primary down. A failover still needs at least
  a majority. With two Sentinels and one unavailable, the survivor cannot
  authorize a failover even with quorum set to one. The documentation
  recommends at least three independently placed Sentinels.
- **Valkey Cluster** needs a majority of its primaries to agree on a failover,
  so it starts at three primaries.
- **Two primaries that replicate to each other** do not exist in open-source
  Valkey.

In this pair, Valkey replicates the data and an operator approves promotion.

[What happens if one of two Sentinels stops?](test/results/acknowledgements.md#can-one-sentinel-authorize-a-failover)
We kept A and B running and checked `SENTINEL CKQUORUM`. With one
monitor left, even quorum 1 could not authorize an election.

[Four manual commands on a healthy pair](test/results/acknowledgements.md#who-can-write-after-a-manual-command)
show when the native `FAILOVER` is enough and why detaching a live
replica can leave two writable servers. Run `make compare` on a test host.

[An interrupted write test](test/results/acknowledgements.md) compares
ordinary SET replies, `WAIT 1 100` and the server lag limit. At recovery
also check [hash field expiration and stream state](test/results/verify-scope.md).
Two matching values can expire at different times.

## Quick start

Use two disposable nodes with synthetic data and dedicated test credentials.
[Install and roll back](https://github.com/fjvbn2003/duet-lab/blob/main/docs/deployment.md) covers the verified client bundle. Rolling the client back does not undo database changes.

Host ports default to `127.0.0.1`. To connect two hosts, replace the
example addresses with the private link addresses of your servers.
[Port settings and upgrades](docs/operations.md#port-settings)

On both servers: Podman (measured with 5.8.2; Quadlet needs 4.4 or later
according to the Podman documentation) or Docker (measured with 29.7.2),
Python 3.6+ (measured with 3.9.25 and 3.9.6), and the Valkey image. Port 6379
must be reachable from the other server; nothing else crosses the link.

valkeyduet uses Podman unless told otherwise (`--runtime docker` or
`VALKEYDUET_RUNTIME=docker`). On a host that has Docker and no Podman it picks
Docker by itself.

A server that cannot pull the image gets it as a file:

```sh
bin/valkeyduet bundle                    # where the image is: writes valkeyduet-image.tar and its .sha256
bin/valkeyduet load valkeyduet-image.tar # on each server, after copying both files
```

Then:

```sh
(umask 077; set -C; bin/valkeyduet secret > duet.secret)  # generate once and distribute privately to both hosts

# on server 1
bin/valkeyduet up --role primary --peer 192.0.2.12 --announce 192.0.2.11 \
  --publish 192.0.2.11:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
# on server 2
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

`verify` on the same pair, after 200001 keys had been loaded, printed
`IDENTICAL: 200001 keys`.

And on the primary 12 s after the link to the replica was cut (exit status 1):

```text
this node                          primary, Valkey 9.2.2, 1000 keys
peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.12:6379: Connection timed out)   <--
replication link                   no replica connected   <--
writes without a replica           accepted
DEGRADED
```

(Output from the test rig on the x86_64 host, where the two nodes are
containers on one machine and `10.94.0.0/24` is the rig's stand-in for the
wire between two servers. The canary time is not what a real network would
give.)

`--role` matters on the first start only. Afterwards the data directory
remembers the node's role, so a node that became a replica through `switch`
is still a replica after a reboot.

`up` writes a random admin password to `~/.config/valkeyduet/valkeyduet/` and
mounts that directory into the container, read-only. To open an admin session
on a node:

```sh
bin/valkeyduet cli            # valkey-cli as the local admin
bin/valkeyduet cli dbsize
```

Applications connect to port 6379 of the primary. After a switch the old
primary answers writes with `READONLY`, and the application must try the other
node. It needs both addresses for that, or a [load balancer that follows the
primary](docs/routing.md). Give applications their own ACL users in
a file and pass it to `up` on both nodes with `--extra-config`; ACL users are
not replicated (checked once by hand on the arm64 host, see
[docs/scenarios.md](docs/scenarios.md#supplementary-check)).

The whole sequence with every answer, from the image file to a returned old
primary, is in [examples/README.md](examples/README.md).

### Started by systemd (rootless Podman)

```sh
bin/valkeyduet quadlet --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
  --publish 192.0.2.12:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
systemctl --user daemon-reload
systemctl --user start valkeyduet
loginctl enable-linger "$USER"     # without this the container stops when you log out
```

Measured on the x86_64 host (t11): systemd started the generated unit, the
node followed the primary, and `switch` and `verify` worked against it.

New units stay stopped after reboot. Lingering keeps the user session
available. Check the peer and both roles before starting the unit manually.
See the [earlier restart policy test](test/results/operations.md#rolling-reboot)
and [upgrade instructions](docs/recovery.md).

## Monitor an existing pair

Use `check` for periodic, read-only monitoring of roles, replication IDs, link and offset gap.
`status` also sends a test message through replication by default.
Both ask the primary whether it accepts writes, without writing a key. A
primary that refuses them (failed save, `maxmemory`) is not healthy.

```sh
bin/valkeyduet check --json
bin/valkeyduet check --prometheus --max-lag-bytes 1048576
```

A healthy check exits 0. A degraded check exits 1. The threshold above is an example.
A failed administrative login can coexist with a live replication link. Isolate the old primary before making a promotion decision.

See the [operations guide](docs/operations.md) for metrics and recovery steps.
To let a load balancer follow the primary, run [`serve`](docs/routing.md).
To try a partition on a disposable pair, run
`./duet-lab run valkey --report replay.html` in [Duet Lab](https://github.com/fjvbn2003/duet-lab).

## Commands

Every command runs on a node and acts on that node's container (`--name`,
default `valkeyduet`). Only `switch` changes anything on the other node.

| Command | What it does |
|---|---|
| `secret` | Prints a random secret for `--secret-file`. |
| `up --role primary\|replica --peer HOST[:PORT] --secret-file F` | Starts this node's container. `--dry-run` prints the `podman run` or `docker run` lines. `--alone` starts the [only remaining primary](docs/recovery.md#restarting-the-only-remaining-node). `--restore FILE` loads an [RDB backup](docs/recovery.md#both-copies-are-lost) into a new primary. |
| `quadlet ...` | Writes the same container as a Podman Quadlet unit. |
| `down` | Stops and removes the container. Data and config stay. |
| `check [--json] [--max-lag-bytes N]` | Read-only replication checks. Also accepts `--prometheus`. |
| `serve [--listen HOST:PORT]` | Read-only HTTP role checks on `/primary`, `/replica`, `/health` and `/state` for a [load balancer](docs/routing.md). |
| `status [--json]` | Roles and the Valkey version of both nodes, the replication link, how many bytes the replica is behind, whether the primary accepts writes, and the time a canary takes to reach the replica. Exit 0 healthy, 1 degraded. |
| `switch` | Planned exchange of roles with Valkey's `FAILOVER`. Needs both nodes. Run it on either one. |
| `promote --plan [--solo]` | Review the candidate and loss risk. Complete [operator confirmation](docs/recovery.md) to change the role. |
| `rejoin [--yes]` | This node, a former primary, becomes a replica of the peer. Without `--yes` it only shows what this node has that the peer does not. With it, writes on this node are held and a snapshot is kept first. |
| `verify [--wait N] [--min-keys N] [--summary] [--ignore-ttl] [--json]` | Compare keys, expiry and stream recovery state. Exit 0 for a match, 1 for differences, 2 if comparison is incomplete. [Scope and cost](docs/operations.md#compare-both-copies). |
| `cli [ARGS]` | `valkey-cli` on this node as the local admin. |
| `bundle [--out FILE]` | Saves the Valkey image to a tar file and writes `FILE.sha256` next to it. Does not pull: the image must be on the machine. |
| `load FILE` | Checks FILE against `FILE.sha256` and refuses it if they differ. Then loads it, prints the image's id and platform, and warns if the image is for another processor type than this host's. |
| `version` | The versions of valkeyduet, Python and the runtime; the image of this node's container with its id, platform and the digests the runtime lists for it; the Valkey server version. Without a container it describes the image `up` would use. |

`bin/duetwitness` is a separate command for the optional third machine. It has its
own [guide](docs/witness.md), and nothing above needs it.

`up` and `quadlet` also take `--data` (named volume or host directory),
`--publish` (default `127.0.0.1:6379:6379`), `--network`, `--image`, `--conf`,
`--announce`, `--require-replica`, `--max-lag`, `--persistence aof|rdb|none`,
`--backlog-size`, `--repl-timeout`, `--extra-config` and `--replace-data`.
Every command that touches a container takes `--runtime podman|docker`.

`--announce HOST[:PORT]` must match the address the other node uses in
`--peer`. Set it on both nodes. A saved primary checks this address on
its replica before serving clients. Start the replica first after a full
outage. Use the [restart and fencing instructions](docs/recovery.md)
before upgrading, replacing a volume or bringing back the former primary.

## Changing roles

There are three ways, and they differ in what they can lose.

| Situation | Command | Loses writes? |
|---|---|---|
| Both nodes up, the other one should be primary (maintenance, reboot) | `switch`, on either node | None observed in t02 |
| The primary is gone | [Manual recovery](docs/recovery.md) on the replica | Whatever the replica had not received (t03) |
| The only remaining primary has to restart | [`up --alone`](docs/recovery.md#restarting-the-only-remaining-node) with an isolation record, or an empty replica on another machine first | Writes that only the lost node has are given up |
| A former primary returns after promotion | [`up --for-rejoin`](docs/recovery.md#bringing-back-the-old-primary), review differences, then `rejoin --yes` | Keys only on the old primary are saved in a snapshot before replacement |
| Both copies are lost | [`up --restore FILE`](docs/recovery.md#both-copies-are-lost) on one node, then an empty replica on the other | Everything written after the backup |

### switch

```text
$ bin/valkeyduet switch
switched in 82 ms: the peer is now the primary (it was 0 bytes behind when the switch began)
the old primary follows it again after 82 ms (partial resync)
```

Valkey holds writes on the primary, waits until the replica has everything,
and hands over. A client that was writing sees one pause and then a `READONLY`
error from the old primary. Measured with one client writing as fast as it
could, eight switches on each host (t02):

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| Time until the other node was primary | 82, 541, 613, 481, 415, 461, 308, 537 ms | 430, 531, 416, 995, 130, 986, 101, 994 ms |
| The client's longest wait between two acknowledged writes (three loads) | 131.3 to 675.8 ms | 475.5 to 996.3 ms |
| Errors the client saw | 8, one per switch | 8, one per switch |
| Acknowledged writes missing on the new primary | 0 of 592277 | 0 of 60871 |
| Four switches with no client writing | 1, 1, 3, 1 ms | 3, 88, 4, 100 ms |

After a switch both nodes store their new role in the data directory.
Restarting both containers did not undo it (t02).

### Operator-confirmed promotion

A disconnected replica stays in that role. Pause application writes. Use
independent power or management controls to prevent the old writer from
serving clients or restarting. Record its identity and the evidence. The
record ID documents your decision. This tool cannot enforce an external fence.

Run the following on the replica. **Stop after the first command.** Review
the candidate (run ID, replication history and offset), backups and client acknowledgements.
If the loss is unacceptable, leave writes paused.

```sh
bin/valkeyduet promote --plan
```

Confirm once within five minutes on the same host, as the same user and
with the same options. Run this block in an interactive terminal only after
verifying isolation, reconciling accepted requests and accepting the risk of
loss. Enter the code and a non-secret incident ID when prompted. If unsure,
cancel input with Ctrl+C and keep writes paused.

```sh
(
  if ! test -t 0
  then
    printf '%s\n' 'Use an interactive terminal.' >&2
    exit 1
  fi
  printf '%s\n' 'Enter the one-time plan code' >&2
  IFS= read -r CODE || exit 1
  test -n "$CODE" || exit 1
  printf '%s\n' 'Enter the incident ID for the verified isolation' >&2
  IFS= read -r RECORD || exit 1
  test -n "$RECORD" || exit 1
  bin/valkeyduet promote --confirm "$CODE" --peer-fenced "$RECORD" --accept-data-loss
)
```

Follow the [recovery and upgrade procedure](docs/recovery.md) to rejoin
the old node. Compare both copies and reconcile client acknowledgements
before routing writes.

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

With `--yes` the node writes a snapshot to
`/data/valkeyduet-backup/before-rejoin-<time>-<nonce>.rdb`, then follows the peer.
Its own data is replaced. Writes on the node are held from before the snapshot
until it follows the peer. A client that still reaches it waits, then gets
`READONLY`, and `rejoin` prints a warning. Isolate the node first anyway. In the three cases measured on each host (old
primary killed and restarted; link cut with no write on the old primary; link
cut with 20 writes on it) the peer sent a complete copy every time (full
resync), and the discarded keys were in the snapshot (t04). The snapshot is a
normal Valkey RDB file; nothing merges it back for you.

## How safe is an acknowledged write

Replication is asynchronous in every mode. What you choose is what the
primary does when it has no replica. All numbers are from t03 and t06 of the
two release runs; "lost" means acknowledged to the client and not on the
replica.

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| **Default.** Primary killed, link healthy until then, 8 runs | 0 lost of 557902 acknowledged | 0 lost of 67114 |
| Primary killed 2 s after the link broke | 417 of 976 lost: all those after the break | 286 of 654 lost |
| The same with `WAIT 1 100` after every write | 0 confirmed writes lost, 11 reported unconfirmed | 0 lost, 10 unconfirmed |
| Link cut, replica alive, 20 s | the primary accepted 4125 writes, none refused | 3078 accepted, none refused |
| **`--require-replica`.** Replica stopped; killed | first write refused after 143 ms; 23 ms | 105 ms; 35 ms |
| Link cut, replica alive | first write refused after 10520 ms | 9432 ms |
| Primary killed 15 s after the link broke | 2019 lost (about 10.7 s worth), then 848 refused | 1482 lost (about 11.1 s), then 532 refused |

Not measured: `--require-replica` with a primary killed while the link is
healthy or 2 s after it broke, and the default with a 15 s gap.

`--require-replica` sets `min-replicas-to-write 1` and
`min-replicas-max-lag 10`. This checks recent contact and cannot guarantee
a maximum loss. With one node down, the other one eventually refuses
writes with `NOREPLICAS Not enough good replicas to write.`, also after a
`promote`. Only if you accept the risk of writing without a replica,
[use `--solo` in both confirmation steps](docs/recovery.md).

[How many writes still fit?](test/results/write-limit.md) With `--max-lag 1`,
A accepted 9, 10 and 10 writes in three two-VM trials. B had none of those
keys during the cut. A stayed up and all reached B after reconnection.

A client that must know that one particular write reached the replica sends
`WAIT 1 <ms>` after it and treats a reply of 0 as "not confirmed". Measured
(t03): with `WAIT 1 100` after every write, no confirmed write was lost in
any run on either host, including the run with the broken link. One client
then wrote 6528 to 6701 writes per second instead of 14666 to 15004 on the
x86_64 host, and 683 to 809 instead of 1480 to 1666 on the arm64 host.

The results with a healthy link are what one machine can show: the replica is
a fraction of a millisecond away. The [two-VM stop tests](docs/two-host-test.md)
also found no missing acknowledged keys in six runs with the link healthy.
The [100 kB experiment](test/results/acknowledgements.md) found missing
keys even with a connected link. Keep a separate client receipt log.

## Persistence

A replica can copy an empty or older data set from a restarted primary.
Start the replica first and compare histories before resuming application writes.
Both roles use `--restart no`. A missing role file blocks a container restart.

| `--persistence` | Checks before serving as a saved primary | Remaining risk |
|---|---|---|
| `aof` (default) | Validate the AOF manifest and segments, then check the expected disconnected replica | An acknowledged write may still be absent from the file |
| `rdb` | Validate the snapshot checksum and require the same replication ID and exact offset as the replica | A missing history or harmless offset difference also blocks the restart |
| `none` | Refuse to restart a saved primary | A volatile node loses its memory when it stops |

In the current t07 drill a snapshot held 1,000 keys and the replica had
1,500. Startup was refused and the replica kept all 1,500. A clean RDB
shutdown with matching positions allowed a restart. Earlier versions
[reproduced the rollback](docs/scenarios.md#t07-persistence-traps).
Never reuse a blank volume as a replacement primary. Preserve the survivor
and review [manual recovery](docs/recovery.md).

How a restarted node catches up also depends on this setting. A node that
loaded its data from the append-only file needed a complete copy afterwards
(full resync); a cleanly stopped node with `rdb` continued where it had
stopped (t07, t08). With a large data set that is the difference between
seconds and a full transfer.

## Failure scenarios

The following table records the earlier version. Its t04 and t07 entries
show the failures the current startup checks are designed to prevent.

`test/scenarios.sh`, one run per column: 92 ok, 0 failed in 873 s on
x86_64 with rootless Podman, and 87 ok, 0 failed in 764 s on arm64 with
Docker (there the systemd half of t11 is skipped). Both nodes were containers
on one machine, so the times contain no real network delay. On the arm64
machine 14 other containers were running when the run started. The x86_64
host is a virtual machine that ran no other container then; what else its
physical host was doing is not known. A second run on x86_64 gave 92
ok, 0 failed in 869 s. What each number means, and where the two hosts
differ, is in [docs/scenarios.md](docs/scenarios.md).

| | Scenario | x86_64, Podman | arm64, Docker |
|---|---|---|---|
| t01 | `up` on an empty pair, primary and replica | 1890 ms and 1664 ms | 1864 ms and 1759 ms |
| t01 | One write on the primary until it is readable on the replica (50 writes) | median 0.13 ms (0.12 to 3.03) | median 1.28 ms (0.96 to 2.36) |
| t01 | `status` canary on the primary, 5 runs | 0.4, 0.5, 0.5, 0.8, 0.4 ms | 1.4, 1.5, 1.6, 4.8, 2.0 ms |
| t01 | An empty replica joins a primary holding 200001 keys | 1645 ms | 2099 ms |
| t01 | `verify` of 200001 keys | 2607 ms | 3316 ms |
| t02 | `switch` while a client writes: time until the other node is primary, 8 switches | 82 to 613 ms | 101 to 995 ms |
| t02 | Acknowledged writes missing after those switches | 0 of 592277 | 0 of 60871 |
| t03 | Primary killed (SIGKILL) under load, link healthy: acknowledged writes missing on the replica, 8 runs | 0 of 557902 | 0 of 67114 |
| t03 | Primary loses the link, serves its client 2 s more, is killed | 417 of 976 acknowledged writes missing | 286 of 654 |
| t03 | Manual promotion after primary loss (earlier release) | 4082 ms, most of it waiting for the dead peer | 3548 ms |
| t04 | Old primary returns after a promote: two primaries. `rejoin --yes` there | full resync, link up after 965 ms; its own keys gone, all in the snapshot | full resync, 365 ms |
| t05 | Link cut for 15 s and for 75 s, writes meanwhile. Replica complete after the link returned | 4383 ms (partial resync) and 304 ms (partial resync) | 347 ms (partial resync) and 948 ms (partial resync) |
| t05 | The same with a 1mb backlog and 3 MB written during the cut | full resync, 6718 ms | full resync, 729 ms |
| t06 | `--require-replica`: first write refused after the replica stops, is killed, loses the link | 143 ms, 23 ms, 10520 ms | 105 ms, 35 ms, 9432 ms |
| t07 | Persistence traps (table above); wiped data directory refused | 9 checks ok | 9 checks ok |
| t08 | Replica stopped, 20000 keys written, replica started: complete after | 1934 ms with `aof` (full resync), 57 ms with `rdb` (partial resync) | 1824 ms (full resync), 38 ms (partial resync) |
| t09 | `verify` finds 8 differences made on purpose in 13 keys | all 8 | all 8 |
| t10 | Passwords in process lists, container definitions, logs | none in 133 samples | none in 51 samples |
| t11 | Quadlet unit run by systemd | 6 checks ok: started, followed, `switch`, `verify` | unit content checked; the rest skipped (needs Podman and systemd) |
| t12 | `bundle` and `load`: image file with checksum, a cut file refused | 5 checks ok, file of 131787264 bytes | 5 checks ok, 50994176 bytes |

## Tested with

**The VM is up but Valkey is still down.** That was the expected result in
our [Ubuntu reboot test](test/results/ubuntu/rolling-reboot.json). We installed
the units without an automatic start target. After restarting B, we checked
that its unit was inactive and started it as the same replica. We repeated
the check on A and started it as the original primary. Both returned `v4`
after the last write.

In a [separate network cut](test/results/ubuntu/two-guest.json), B still held
`v1` after A accepted `v2`. A quiet replica may be missing an accepted write.

valkeyduet 0.1.0. Each line is one run. The header of every log is printed by
the test itself.

| Started (UTC) | Host | Runtime | Valkey | What ran | Result | Log |
|---|---|---|---|---|---|---|
| 2026-12-10T18:38:04Z | x86_64 virtual machine, Rocky Linux 9.8, kernel 5.14.0-687.10.1.el9_8.0.1, 2 CPUs, SELinux enforcing | Podman 5.8.2, rootless | server 9.2.2; image `docker.io/valkey/valkey:9.2`, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01 to t12 | 92 ok, 0 failed, 873 s | [scenarios](test/results/0.1.0-x86_64-podman-scenarios.log) |
| 2026-12-10T18:53:13Z | the same | the same | the same | the same, second run | 92 ok, 0 failed, 869 s | [scenarios, run 2](test/results/0.1.0-x86_64-podman-scenarios-run2.log) |
| 2026-12-10T19:08:09Z | the same | the same | the same | `test/hostdir.sh` (data in a host directory, `:Z` label) | 9 ok, 0 failed | [hostdir](test/results/0.1.0-x86_64-podman-hostdir.log) |
| 2026-12-10T19:08:32Z | the same | the same | the same | `test/walkthrough.sh` | completed | [walkthrough](test/results/0.1.0-x86_64-podman-walkthrough.log) |
| 2026-12-10T19:09:16Z | the same | the same | the same | `test/offline.sh` (image removed, loaded from the `bundle` file) | 7 ok, 0 failed | [offline](test/results/0.1.0-x86_64-podman-offline.log) |
| 2026-12-10T18:40:21Z | arm64, macOS 26.5.2 (Darwin 25.5.0), 10 CPUs | Docker Desktop, engine 29.7.2, Linux VM with kernel 7.0.12-linuxkit | server 9.2.2; the same tag, id `sha256:1789cb9924bd…`, linux/arm64 | `test/scenarios.sh`, t01 to t12 (systemd half of t11 skipped) | 87 ok, 0 failed, 764 s | [scenarios](test/results/0.1.0-arm64-docker-scenarios.log) |
| 2026-12-10T18:53:07Z | the same | the same | the same | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-arm64-docker-hostdir.log) |
| 2026-12-10T18:53:30Z | the same | the same | the same | `test/walkthrough.sh` | completed | [walkthrough](test/results/0.1.0-arm64-docker-walkthrough.log) |
| 2026-12-10T18:54:15Z | the same | the same | the same | `test/offline.sh` | 7 ok, 0 failed | [offline](test/results/0.1.0-arm64-docker-offline.log) |
| 2026-12-10T19:37:39Z | CI, GitHub-hosted runner `ubuntu-24.04`: Linux 7.0.0-1020-azure x86_64, Ubuntu 24.04.5 LTS, 2 CPUs | Docker, engine 28.0.4 | server 9.2.2; the same tag, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01 to t12 (systemd half of t11 skipped) | 87 ok, 0 failed, 806 s | [scenarios](test/results/0.1.0-ci-ubuntu-docker-scenarios.log) |
| 2026-12-10T19:51:07Z | the same | the same | the same | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-ci-ubuntu-docker-hostdir.log) |
| 2026-12-10T19:37:38Z | CI, a runner of the same image: Linux 7.0.0-1020-azure x86_64, Ubuntu 24.04.5 LTS, 2 CPUs | Podman 4.9.3, rootless | server 9.2.2; the same tag, id `sha256:80a99d0da7e6…`, linux/amd64 | `test/scenarios.sh`, t01 to t12 | 92 ok, 0 failed, 800 s | [scenarios](test/results/0.1.0-ci-ubuntu-podman-scenarios.log) |
| 2026-12-10T19:51:04Z | the same | the same | the same | `test/hostdir.sh` | 9 ok, 0 failed | [hostdir](test/results/0.1.0-ci-ubuntu-podman-hostdir.log) |

On both hosts the pull of that tag resolved to the same index digest,
`sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91`
(the tags `9.2.2` and `9.2` pointed to it on 2026-12-10). The full ids and
digests are in the log headers, and
[test/results/README.md](test/results/README.md) lists every kept log,
including the earlier runs.

The four CI lines are one run of the workflow in `.github/workflows/ci.yml`
on runner image `ubuntu-24.04`, version 20261129.29.1. The headers of its logs list
the same index digest. The lint job of that run checked the test scripts
with ShellCheck at level `warning` and reported nothing
([notes](test/results/0.1.0-ci-ubuntu-notes.txt)); the job does not print
ShellCheck's version.

To see what a node of yours runs:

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

(From the x86_64 host. The first two digest lines are what the image was
pulled by, the index and the linux/amd64 image. The third is one Podman
listed after the same image had been loaded from a `bundle` file during the
tests; compare image ids, not digests, between a pulled and a loaded image.)

## Known limitations

- **No automatic failover by default, no fencing.** Everything in "Read this
  first". The optional [witness](docs/witness.md) is experimental and has only been
  run with all parts on one machine.
  Clients follow the primary only through [a load balancer](docs/routing.md) or
  by trying both addresses. The HAProxy and keepalived examples ran in CI on one
  machine, not between two servers.
- **Writes stop when the primary stops** until a person promotes the replica.
- **`rejoin` discards.** The node's own writes survive only in the snapshot.
  In all measured cases the rejoin was a full copy, also when the old primary
  had taken no write while it was cut off.
- **The link is not encrypted.** No TLS between the nodes; use a private link
  or a tunnel ([SECURITY.md](SECURITY.md)).
- **`verify` scans both nodes** and keeps a digest for each key in memory.
  A large stream or hash can block normal requests. Pause writes and test
  on a representative pair before scheduling. For example,
  `bin/valkeyduet verify --min-keys 1 --summary --json` requires data
  and omits key names. See [what the comparison catches](test/results/verify-scope.md).
- **ACL users, and settings changed at run time with `CONFIG SET`, are not
  replicated** and not kept across a restart. Put them in a file for
  `--extra-config` on both nodes.
- **One replica.** `switch` refuses a primary with more than one.
- **`bundle` saves the image for the processor type of the machine it runs
  on.** A file made on arm64 holds a linux/arm64 image, which is not what an
  x86_64 server needs. `load` compares the image's platform with the host's
  and warns when they differ; that warning was not exercised, because no
  file was carried between the two processor types. Loading a file made by
  Docker into Podman, or the other way round, was not measured either.
- **Remaining gaps** include power loss, Podman on macOS, Quadlet on
  arm64, versions other than Valkey 9.2.2, Redis, larger data sets, TLS
  and clock differences. See [test scope](docs/two-host-test.md).

## Development

```sh
make lint                   # syntax of the tool and the scripts; shellcheck if installed
make test                   # all scenarios; 13 to 15 minutes on the two test hosts
make test T="t01 t02"       # some of them
make routing                # the HAProxy, keepalived and systemd examples; needs those programs and Linux
make witness                # automatic failover with a witness; test/witness.sh explains its options
make clean                  # list runs, then use make clean RUN=<run-id>
```

The other checks are run directly: `test/hostdir.sh`, `test/walkthrough.sh`,
and `test/offline.sh`, which saves a private test tag, removes that tag and
restores it from the archive. The source image stays in the local cache. CI runs `make lint STRICT=1` (with ShellCheck),
`test/scenarios.sh` and `test/hostdir.sh` on every pull request, the two
scripts once with Docker and once with Podman. The job `routing` runs
`test/routing.sh`: the HAProxy part with both, the rest with Docker only.
[CONTRIBUTING.md](CONTRIBUTING.md) has the rules.

## Related

Two service nodes. No automatic promotion by default. Check the old writer is isolated before changing who can write.

[Two-VM trial](test/results/operations.md) · [Two manual recovery drills](test/results/manual-recovery.md) · [Expired approval and rejoin](test/results/approval-expiry.md)

[Restore drill](https://fjvbn2003.github.io/duet-lab/recovery.html?engine=valkey) · [Compare alternatives](https://fjvbn2003.github.io/duet-lab/compare.html?tool=valkeyduet&lang=en) · [Tool guide](https://fjvbn2003.github.io/duet-lab/tools.html?tool=valkeyduet&lang=en) · [12 recovery cases](https://fjvbn2003.github.io/duet-lab/cases/)

Two-node tools in the same series: [pgduet](https://github.com/fjvbn2003/pgduet) (PostgreSQL) · [mariaduet](https://github.com/fjvbn2003/mariaduet) (MariaDB) · [clickduet](https://github.com/fjvbn2003/clickduet) (ClickHouse) · [etcdduet](https://github.com/fjvbn2003/etcdduet) (etcd) · [weedduet](https://github.com/fjvbn2003/weedduet) (SeaweedFS) · [sqliteduet](https://github.com/fjvbn2003/sqliteduet) (SQLite) · [couchduet](https://github.com/fjvbn2003/couchduet) (CouchDB) · [natsduet](https://github.com/fjvbn2003/natsduet) (NATS JetStream) · [s3duet](https://github.com/fjvbn2003/s3duet) (S3) · [ociduet](https://github.com/fjvbn2003/ociduet) (OCI images) · [gitduet](https://github.com/fjvbn2003/gitduet) (Git). [Duet Lab](https://github.com/fjvbn2003/duet-lab) compares them and ships the offline kit.

[Report a problem or share a trial](https://github.com/fjvbn2003/valkeyduet/issues/new/choose) · [Branches](BRANCHING.md) · [Security](SECURITY.md)
