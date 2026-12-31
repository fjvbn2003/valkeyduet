# Measured scenarios

> **Historical test output.** Command lines and boot settings in these logs
> refer to the versions listed below. Use the current [recovery guide](recovery.md)
> for fencing, confirmation, restarts and rejoining.

`test/scenarios.sh` starts two Valkey nodes with the real `valkeyduet up`,
breaks them in eleven ways, checks `bundle` and `load`, and prints what it
measured. This page describes each scenario, quotes the output of one run on
the x86_64 host in full, and puts the numbers of the arm64 host next to it.

Every number on this page is copied from a log in
[`test/results/`](../test/results/README.md). Each run was made once; nothing
here is an average unless the line says "median". Where a time differs a lot
between runs, the page says so and names the logs.

## Test hosts

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| Log | [`0.1.0-x86_64-podman-scenarios.log`](../test/results/0.1.0-x86_64-podman-scenarios.log) | [`0.1.0-arm64-docker-scenarios.log`](../test/results/0.1.0-arm64-docker-scenarios.log) |
| Started (UTC) | 2026-12-10T18:38:04Z | 2026-12-10T18:40:21Z |
| Host | Linux 5.14.0-687.10.1.el9_8.0.1.x86_64 x86_64, Rocky Linux 9.8 (Blue Onyx), 2 CPUs, 3833069568 B memory | Darwin 25.5.0 arm64, macOS 26.5.2, 10 CPUs, 68719476736 B memory |
| Runtime | podman version 5.8.2, rootless true, crun, network netavark, storage overlay | docker client 29.7.2, engine 29.7.2 linux/arm64, Docker Desktop, kernel 7.0.12-linuxkit, 10 CPUs, 8319504384 B memory |
| Tool | valkeyduet 0.1.0, Python 3.9.25, bash 5.1.8(1)-release | valkeyduet 0.1.0, Python 3.9.6, bash 3.2.57(1)-release |
| Valkey | 9.2.2, build `e1fde3e9bfd988f7`, linux/amd64 | 9.2.2, build `7e63fd2e387ca13`, linux/arm64 |
| Image id | `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91` |
| Other containers running at the start | 0 | 14 |
| Result | 92 ok, 0 failed | 87 ok, 0 failed; the systemd half of t11 skipped |
| Time, rig start to last scenario | 873 s | 764 s |

The x86_64 host is a virtual machine with SELinux enforcing; the scenarios ran
there a second time
([`0.1.0-x86_64-podman-scenarios-run2.log`](../test/results/0.1.0-x86_64-podman-scenarios-run2.log),
started 2026-12-10T18:53:13Z): 92 ok, 0 failed, 869 s.

On both hosts the pull of `docker.io/valkey/valkey:9.2` resolved to the index
digest `sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91`.

`test/scenarios.sh` and `test/hostdir.sh` also run in this repository's CI, on
a GitHub-hosted `ubuntu-24.04` runner (Linux 7.0.0-1020-azure x86_64, Ubuntu 24.04.5 LTS, 2 CPUs), once
with Docker (engine 28.0.4) and once with rootless Podman (4.9.3). The run kept
in `test/results/`: with Docker 87 ok, 0 failed in 806 s, the systemd
half of t11 skipped
([log](../test/results/0.1.0-ci-ubuntu-docker-scenarios.log), started
2026-12-10T19:37:39Z); with Podman 92 ok, 0 failed in 800 s
([log](../test/results/0.1.0-ci-ubuntu-podman-scenarios.log), started
2026-12-10T19:37:38Z). No number below is taken from those two logs.

The two nodes are containers on one host, `vd-a` and `vd-b`. Each has its own
network, and a third network (`10.94.0.0/24`) stands in for the wire between
two servers. The partition takes both nodes off that network. So the times
below contain no real network delay, and the two nodes share the host's CPUs
and disk. The header of each log says how many other containers were running
when the run started: 14 on the arm64 host, 0 on the x86_64 host. What they did
during the run was not recorded, and the x86_64 host is a virtual machine
whose physical host may have been busy with other work.

How the times are taken:

- Times of a `valkeyduet` command are wall time of the whole command, Python
  start and `podman exec` or `docker exec` included, unless the line quotes
  the tool's own message ("switched in N ms").
- "Until the replica has it" times come from `test/probe.py`, which keeps one
  `valkey-cli` open inside the container and polls. One round trip through
  that path cost 0.05 ms on the x86_64 host and 0.59 ms on the arm64 host,
  where every byte crosses into Docker Desktop's Linux VM; shorter times are
  not resolved.
- The writing client in t02, t03 and t06 is the same program: one connection,
  one `SET` at a time unless the line says otherwise. Its rate is bounded by
  that path, not by Valkey. That is why the same client wrote about ten times
  as fast on the x86_64 host.

Memory, as the runtime reported it once during t01 with 200001 small keys
loaded: 75.67MB and 62.89MB for the two containers on x86_64
(`podman stats`), 73.5MiB and 65.43MiB on arm64 (`docker stats`).

A [later two-VM run](two-host-test.md) covers planned and unplanned
changes of primary over a real link. The numbers in t03 below are from one host.

## Not measured

- A reboot or power loss of a host. The scenarios stop or kill containers.
- Podman on macOS, and the Quadlet unit on arm64. Docker on Linux ran only in
  CI: the checks passed there, and no time on this page comes from it.
- Valkey versions other than 9.2.2, and Redis.
- Data sets larger than 200001 small keys (35.44M of memory, as Valkey
  reports it), and values larger than
  8 MiB.
- TLS. valkeyduet does not configure it.
- Clock differences between the nodes.
- More than one client, and clients other than the test's own.
- A `bundle` file made by one runtime and loaded by the other, or made on one
  processor type and loaded on the other.
- Sentinel and Valkey Cluster. What the README says about them is general
  knowledge.

## Where the two hosts differed

| | x86_64, Podman | arm64, Docker |
|---|---|---|
| One round trip of the measuring path | 0.05 ms | 0.59 ms |
| One write readable on the replica (median of 50) | 0.13 ms | 1.28 ms |
| One client, one write at a time (t03) | 14666 to 15004 writes/s | 1480 to 1666 writes/s |
| Primary killed, link healthy: acknowledged writes missing on the replica, 8 runs | 0 of 557902 | 0 of 67114 |
| `switch` under load, 8 switches | 82 to 613 ms | 101 to 995 ms |
| State of the container whose data directory was wiped (t07) | stopped | restarting |
| Quadlet unit started by systemd (t11) | yes | skipped: no Podman, no systemd |
| Image file written by `bundle` (t12) | 131787264 bytes | 50994176 bytes |
| Digests the runtime lists for an image after `load` on a host that did not have it (`test/offline.sh`) | one, `sha256:b47b071e…`, which is not one it was pulled by | the registry's, as before |

The outcome of every check was the same on both hosts. The times differ, and
the next sections give both.

## The scenarios

The blocks are the x86_64 run, complete. Lines starting with `|` are output of
`valkeyduet` itself.

### t01 start, join, one write

Starts an empty pair, checks `status` and `version`, then measures the delay
of single writes, a bulk write, one large value, `verify`, and an empty
replica joining a loaded primary.

```text
| node up as primary in 789 ms (new data directory, 0 keys)
| node up as replica of 10.94.0.11:6379 in 1620 ms (0 keys)
the two `valkeyduet up` commands took 1890 ms (primary) and 1664 ms (replica), python and container start included
ok    status says HEALTHY on the primary
ok    status says HEALTHY on the replica
| this node                          primary, Valkey 9.2.2, 0 keys
| peer                               replica of 10.94.0.11:6379, Valkey 9.2.2, 0 keys
| replication link                   up, last data from the primary 1 s ago
| replica is behind by               0 bytes (primary at offset 289)
| a write here reaches the peer      0.3 ms
| writes without a replica           accepted
| HEALTHY
ok    status shows the Valkey version of both nodes (A 9.2.2, B 9.2.2)
| valkeyduet 0.1.0
| python     3.9.25
| runtime    podman version 5.8.2
| container  vd-a
| image      docker.io/valkey/valkey:9.2
| image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
| platform   linux/amd64
| digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
| digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
| server     Valkey 9.2.2
ok    version prints the tool version, the image id and the server version
ok    the replica refuses writes: READONLY You can't write against a read only replica.
50 single writes on A: readable on B after 0.13 ms (median; 0.12 to 3.03); SET then WAIT 1 returned after 0.15 ms (median; 0.14 to 0.73); one round trip through valkey-cli alone costs 0.05 ms
status on the primary, "a write here reaches the peer", 5 runs (ms): 0.4 0.5 0.5 0.8 0.4
status on the replica, "this node has the primary's writes", 5 runs (ms): 0.9 0.9 1.0 1.0 0.8
ok    200000 keys written by one script on A in 441 ms; all on B 64 ms after the script returned
ok    one 8 MiB value complete on B 69 ms after the write returned
ok    verify: IDENTICAL: 200001 keys, compared in 2607 ms
memory of the two containers with 200001 keys, as the runtime reports it: vd-a 75.67MB / 3.833GB;vd-b 62.89MB / 3.833GB;
ok    an empty replica joined a primary holding 200001 keys (35.44M in memory): `up` returned after 1645 ms with all keys copied
ok    verify says IDENTICAL
with Valkey's own default (repl-diskless-sync-delay 5) instead of valkeyduet's 0: replica `up` took 5675 ms on an empty pair
```

- The replica's `up` includes the first full copy from the primary. Valkey
  waits 5 s before such a copy by default; valkeyduet sets that wait to 0
  (last line: the same start with Valkey's default).
- "Readable on B" and "SET then WAIT 1" are two views of the same delay: the
  first polls the replica, the second asks the primary to report when the
  replica has acknowledged. Both are within a few round trips of the
  measuring path.
- The bulk write is one script on the primary, so it measures Valkey and the
  link, not a client.

| arm64, Docker | |
|---|---|
| The two `up` commands | 1864 ms and 1759 ms |
| Readable on the replica, median of 50 (range) | 1.28 ms (0.96 to 2.36) |
| `SET` then `WAIT 1`, median (range) | 1.31 ms (0.75 to 2.15) |
| `status` canary on the primary; check on the replica | 1.4, 1.5, 1.6, 4.8, 2.0 ms; 1.9, 1.1, 1.2, 1.0, 1.3 ms |
| 200000 keys by one script; all on the replica after | 421 ms; 45 ms |
| One 8 MiB value on the replica after | 43 ms |
| `verify` of 200001 keys | 3316 ms |
| Empty replica joins the primary with 200001 keys | 2099 ms |
| Replica `up` with Valkey's default delay of 5 s | 6852 ms |

### t02 planned switch

Four switches on an idle pair, then one switch from each side while a client
writes, a restart of both containers, six more switches under one continuous
load, and a switch with the replica down.

```text
four switches with no client writing, time from the command until the other node was primary (ms): 1 1 3 1
| switched in 82 ms: the peer is now the primary (it was 0 bytes behind when the switch began)
| the old primary follows it again after 82 ms (partial resync)
ok    switch run on the primary: B is the primary now, A follows it
client: 113346 writes acknowledged (14266.0/s); between two acknowledgements 0.066 ms normally, 131.3 ms at the longest; errors seen: 1, the first: READONLY You can't write against a read only replica.
ok    all 113346 acknowledged writes are on the new primary
ok    verify says IDENTICAL
ok    both containers restarted: the exchanged roles were remembered
| switched in 541 ms: this node is now the primary (it was 81320 bytes behind when the switch began)
| the old primary follows it again after 542 ms (partial resync)
ok    switch run on the replica: A is the primary again
client: 108153 writes acknowledged (13618.0/s); between two acknowledgements 0.064 ms normally, 598.5 ms at the longest; errors seen: 1, the first: READONLY You can't write against a read only replica.
ok    all 108153 acknowledged writes are on the new primary
ok    verify says IDENTICAL
six more switches under one load, time from the command until the other node was primary (ms): 613 481 415 461 308 537
client: 370778 writes acknowledged (12387.0/s); between two acknowledgements 0.068 ms normally, 675.8 ms at the longest; errors seen: 6, the first: READONLY You can't write against a read only replica.
ok    all 370778 acknowledged writes are on the new primary
ok    verify says IDENTICAL
| valkeyduet: a switch needs both nodes: the peer is unreachable (Could not connect to Valkey at 10.94.0.12:6379: Connection timed out).
|   If the primary is gone for good, `valkeyduet promote` on the replica is the other way, and it can lose writes.
ok    with the replica down, switch refuses and changes nothing
```

- The client knows both addresses: when a write gets an error it sends the
  same write to the other node. "Errors seen" counts those `READONLY`
  replies. The write that got the error had not been acknowledged.
- Under load the eight switches took 82, 541, 613, 481, 415, 461, 308, 537 ms; on the idle pair
  1, 1, 3, 1 ms. The primary has to see the replica's acknowledgement of
  the last write before it hands over, and a replica reports its position
  once a second (general knowledge about Valkey replication; the cause was
  not isolated here).
- The old primary continued as a replica with a partial resync every time.

| arm64, Docker | |
|---|---|
| Four idle switches | 3, 88, 4, 100 ms |
| Eight switches under load | 430, 531, 416, 995, 130, 986, 101, 994 ms |
| Client's longest wait in the three loads | 475.5, 574.3, 996.3 ms |
| Acknowledged writes, and how many were missing afterwards | 60871; 0 |
| The client's rate | 1229 to 1356 writes/s |

### t03 the primary is killed

A client writes to the primary, the primary gets SIGKILL, and the test counts
the writes the client had recorded as acknowledged that the replica does not
have.

```text
-- the process is killed, the link to the replica is fine until then
one write at a time, run 1: 44520 acknowledged (15004.0/s), 0 of them not on the replica
one write at a time, run 2: 43280 acknowledged (14666.0/s), 0 of them not on the replica
one write at a time, run 3: 44098 acknowledged (14939.0/s), 0 of them not on the replica
one write at a time: 0 acknowledged writes lost in 3 runs
100 writes sent at a time, run 1: 149914 acknowledged (50043.0/s), 0 of them not on the replica
100 writes sent at a time, run 2: 127651 acknowledged (41916.0/s), 0 of them not on the replica
100 writes sent at a time, run 3: 142239 acknowledged (48621.0/s), 0 of them not on the replica
100 writes at a time: 0 acknowledged writes lost in 3 runs
100 kB values, 50 sent at a time, run 1: 3150 acknowledged (1094.0/s), 0 of them not on the replica
100 kB values, 50 sent at a time, run 2: 3050 acknowledged (1044.0/s), 0 of them not on the replica
100 kB values: 0 acknowledged writes lost in 2 runs
WAIT 1 100 after every write, run 1: 19872 acknowledged (6701.0/s), 0 of them not on the replica
WAIT 1 100 after every write, run 2: 19540 acknowledged (6629.0/s), 0 of them not on the replica
WAIT 1 100 after every write, run 3: 19260 acknowledged (6528.0/s), 0 of them not on the replica
ok    with WAIT 1 after every write, no write the client counted as acknowledged was lost in 3 runs
-- the primary first loses the link to its replica, keeps serving its client, and is killed later (the client pauses 5 ms between writes)
link cut 2 s before the kill: 976 acknowledged (188.0/s), 417 of them not on the replica
ok    every write acknowledged after the link broke is missing on the replica (417 writes); none was refused
link cut 2 s before the kill, WAIT 1 100 after every write: 542 acknowledged (183.0/s), 0 of them not on the replica
ok    with WAIT 1 the client was never told a write was safe when it was not: 0 lost, 11 writes reported as unconfirmed
--require-replica, link cut 15 s before the kill: 2569 acknowledged (188.0/s), 2019 of them not on the replica
--require-replica: the primary went on accepting for about 10.7 s after the link broke (2019 writes, all missing on the replica), then refused 848 writes: NOREPLICAS Not enough good replicas to write.
ok    --require-replica limits the loss to the writes of the first seconds (max-lag 10); it does not prevent it
-- promote
| this node                          replica of 10.94.0.11:6379, Valkey 9.2.2, 1000 keys
| peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.11:6379: Connection timed out)   <--
| replication link                   DOWN for 1 s   <--
| DEGRADED
ok    status on the replica says DEGRADED
ok    promote without --accept-data-loss explains the risk and changes nothing
| this node: replica of 10.94.0.11:6379, Valkey 9.2.2, 1000 keys
| the primary: unreachable (Could not connect to Valkey at 10.94.0.11:6379: Connection timed out)
| the link to the primary has been down for 8 s; this node stopped at replication offset 35985
| Replication is asynchronous. Writes the primary accepted after that offset are not on this node,
| and this node cannot know how many there are. They are lost to the pair when this node takes over.
| PROMOTED: this node is now the primary
| When the old primary returns it still believes it is the primary. Before applications reach it,
| run `valkeyduet rejoin` there.
ok    promote --accept-data-loss: the replica is a primary and accepts writes (4082 ms for the command, most of it the wait for the dead peer to answer)
```

- **Healthy link.** No acknowledged write was missing on the replica in any
  of the 8 runs without `WAIT`, on either host: 0 of 557902 on x86_64
  and 0 of 67114 on arm64. The same was true of the two earlier complete
  runs on arm64. On one machine the replica receives a write within a
  fraction of a millisecond, so the window in which a write is acknowledged
  and not yet replicated is very small. These zeros are the result of this
  rig and not a property of asynchronous replication: with network delay
  between two servers, writes can be acknowledged and lost. How many was not
  measured.
- **After a link failure.** The primary keeps serving its client, and what it
  acknowledged after the break was on no other machine when it died:
  417 of 976 writes on x86_64, 286 of 654 on arm64 (the client
  pauses 5 ms between writes in these runs).
- With `WAIT 1 100` after each write, the client counts a write only when
  `WAIT` returned 1. After the link broke `WAIT` returned 0 and the client
  recorded the write as unconfirmed (11 writes on x86_64, 10 on arm64); each
  such write cost it the 100 ms. No confirmed write was lost on either host.
- `--require-replica` stopped the primary from accepting after about 10 s
  (`min-replicas-max-lag 10`). What it accepted before that was lost:
  2019 writes on x86_64, 1482 on arm64.
- `promote` first tries to reach the primary (to refuse if it is alive); with
  a dead peer that wait is most of the command's time (4082 ms on
  x86_64, 3548 ms on arm64).

| arm64, Docker | |
|---|---|
| One write at a time, 3 runs | 1480 to 1666 writes/s, 0 lost |
| 100 writes at a time, 3 runs | 19241, 16465, 14118 acknowledged, 0, 0, 0 lost |
| `WAIT 1 100` after every write, 3 runs | 683 to 809 writes/s, 0 lost |
| Link cut 2 s before the kill | 286 of 654 lost |
| The same with `WAIT 1 100` | 0 of 351 lost, 10 unconfirmed |
| `--require-replica`, link cut 15 s before the kill | 1482 of 1849 lost, then 532 refused |

### t04 the old primary returns

After a kill under load and a `promote`, the old primary's container is
started again. Then the same with a partition instead of a kill.

```text
ok    the old primary restarted as a primary: the pair has two primaries
| this node                          primary, Valkey 9.2.2, 99028 keys
| peer                               primary, Valkey 9.2.2, 99058 keys
| roles                              BOTH NODES ARE PRIMARY. Nothing is replicated. Choose the node whose data you give up and run `valkeyduet rejoin` there   <--
| writes without a replica           accepted
| DEGRADED
ok    status names the problem
ok    the returned old primary accepts writes (50 written) and none of them reach the other node
| this node: primary, Valkey 9.2.2, 99078 keys
| the peer:  primary, Valkey 9.2.2, 99058 keys
| The two histories cannot be lined up by position (this node loaded its data from disk after a restart).
| Compared key by key: 50 keys exist only on this node, 0 keys differ, 30 keys exist only on the peer.
|   only here     only-a:1
|   only here     only-a:10
|   only here     only-a:11
|   only here     only-a:12
|   only here     only-a:13
|   only here     only-a:14
|   only here     only-a:15
|   only here     only-a:16
|   only here     only-a:17
|   only here     only-a:18
|   ... (40 more; raise --limit to see them)
| Becoming a replica replaces everything on this node with the peer's data.
| Nothing changed. Run again with --yes to keep a snapshot of this node and rejoin.
ok    rejoin without --yes shows what would be lost and changes nothing
50 keys exist only on the old primary: 50 written after its return and 0 accepted before the kill that never reached the replica (the client had counted 0 acknowledged writes as missing)
| snapshot of this node kept at /data/valkeyduet-backup/before-rejoin-20261210T184330Z.rdb (1309130 bytes) in its data directory
| REJOINED: this node follows 10.94.0.12:6379 (full resync, 99058 keys, link up after 965 ms)
ok    rejoin --yes: the old primary follows the new one after a full resync (3897 ms for the command)
ok    verify says IDENTICAL
ok    the old primary holds the new primary's 99058 keys; its own 50 keys are gone from the pair
ok    the snapshot rejoin kept (before-rejoin-20261210T184330Z.rdb) loads in a scratch server: 99078 keys, the discarded ones included
-- the same after a partition instead of a crash (the old primary never stopped)
ok    no write on the old primary during the partition: this node follows 10.94.0.12:6379 (full resync, 1000 keys, link up after 932 ms)
ok    20 writes on the old primary during the partition: this node follows 10.94.0.12:6379 (full resync, 1000 keys, link up after 638 ms)
ok    those 20 writes are gone from the pair (they are in the snapshot)
```

- The restarted old primary is a primary: it has its role file and its data.
  `status` on either node reports two primaries.
- `rejoin` without `--yes` lists what the node has that the peer does not:
  the 50 keys written after its return, plus whatever it had accepted before
  the kill that never reached the replica (0 keys in this run, 0 on
  arm64). The keys "only on the peer" are writes the new primary took
  meanwhile.
- All three rejoins were full resyncs on both hosts, also the one where the
  old primary took no write while it was cut off. (General knowledge, not
  isolated here: an idle primary still advances its replication position with
  the pings it sends, so its position is past the point where the histories
  split.)
- The snapshot was loaded in a third, scratch Valkey container to count its
  keys.

| arm64, Docker | |
|---|---|
| `rejoin --yes` after the kill | full resync, link up after 365 ms, 1579 ms for the command |
| Snapshot kept | 143557 bytes, 12824 keys when loaded |
| Rejoin after a partition, no write; with 20 writes | full resync, 525 ms; full resync, 710 ms |

### t05 link cut for 15 s and 75 s

The link is cut, 100 small values are written on the primary, the link comes
back. "Complete" is when the replica has as many keys as the primary.

```text
-- valkeyduet's settings: repl-timeout 10, backlog 64mb
| this node                          primary, Valkey 9.2.2, 1000 keys
| peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.12:6379: Connection timed out)   <--
| replication link                   no replica connected   <--
| writes without a replica           accepted
| DEGRADED
cut for 15 s, 100 values of 100 bytes written meanwhile. At the end of the cut the replica calls its link down, the primary counts 0 replica(s). Replica complete 4383 ms after the link returned (partial resync)
ok    15 s cut: partial resync
cut for 75 s, 100 values of 100 bytes written meanwhile. At the end of the cut the replica calls its link down, the primary counts 0 replica(s). Replica complete 304 ms after the link returned (partial resync)
ok    75 s cut: partial resync
ok    verify says IDENTICAL
-- Valkey's own repl-timeout (60 s)
cut for 15 s, 100 values of 100 bytes written meanwhile. At the end of the cut the replica calls its link up, the primary counts 1 replica(s). Replica complete 655 ms after the link returned (no resync)
cut for 75 s, 100 values of 100 bytes written meanwhile. At the end of the cut the replica calls its link down, the primary counts 0 replica(s). Replica complete 44606 ms after the link returned (partial resync)
ok    verify says IDENTICAL
-- a backlog of 1mb, and 3 MB written during the cut
cut for 15 s, 300 values of 10000 bytes written meanwhile. At the end of the cut the replica calls its link down, the primary counts 0 replica(s). Replica complete 6718 ms after the link returned (full resync)
ok    more written during the cut than the backlog holds: full resync
ok    verify says IDENTICAL
```

| Replica complete after the link returned | x86_64, Podman | x86_64, second run | arm64, Docker |
|---|---|---|---|
| `repl-timeout 10`, 15 s cut | 4383 ms, partial resync | 5374 ms, partial resync | 347 ms, partial resync |
| `repl-timeout 10`, 75 s cut | 304 ms, partial resync | 301 ms, partial resync | 948 ms, partial resync |
| `repl-timeout 60`, 15 s cut | 655 ms, no resync | 667 ms, no resync | 183 ms, no resync |
| `repl-timeout 60`, 75 s cut | 44606 ms, partial resync | 44611 ms, partial resync | 4049 ms, partial resync |
| 1mb backlog, 3 MB written, 15 s cut | 6718 ms, full resync | 6758 ms, full resync | 729 ms, full resync |

- With valkeyduet's `repl-timeout 10` both nodes had given up on the
  connection by the end of either cut, and the replica reconnected and
  continued with a partial resync, in every run.
- With Valkey's default of 60 s, the 15 s cut went unnoticed by both nodes:
  the replica still called its link up and the primary still counted one
  replica. The old connection carried the missing writes when the link came
  back, so there was no resync at all.
- The times differ more between the two hosts than between most of the
  cases, and the differences were not explained. On the x86_64 host the two
  runs agree with each other: 4383 ms and 5374 ms for the 15 s cut with
  `repl-timeout 10`, 44606 ms and 44611 ms for the 75 s cut with 60 s. On
  the arm64 host the same two cases took 347 ms and 4049 ms, and in three
  earlier runs there the first of them took 1623, 1497 and 43 ms. A replica
  retries its connection about once a second (general knowledge), which
  accounts for a difference of about a second and not for these.
- In all six runs that are kept, the 75 s cut healed more slowly with 60 s
  than with 10 s.
- A partial resync needs the missed writes to fit in the backlog
  (`--backlog-size`, 64mb by default). With 1mb and 3 MB written during the
  cut, the primary sent a full copy.

### t06 --require-replica

A client writes with a 5 ms pause between writes until the first refusal,
while the replica is stopped, killed, or cut off.

```text
ok    with the replica attached the primary accepts writes
| writes without a replica           refused (replicas in good standing: 1)
ok    replica stopped with docker/podman stop (the command took 446 ms): first write refused 143 ms after the command began. Error: NOREPLICAS Not enough good replicas to write.
| writes without a replica           refused (replicas in good standing: 0)   <--
writes accepted again 959 ms after the replica's container was started
ok    replica killed with SIGKILL (the command took 97 ms): first write refused 23 ms after the command began. Error: NOREPLICAS Not enough good replicas to write.
writes accepted again 981 ms after the replica's container was started
ok    link cut, replica alive but out of reach (the command took 250 ms): first write refused 10520 ms after the command began. Error: NOREPLICAS Not enough good replicas to write.
writes accepted again 56 ms after the link returned
| PROMOTED: this node is now the primary
| It was started with --require-replica, so it refuses writes until the other node follows it.
| To accept writes alone, run `valkeyduet promote --accept-data-loss --solo`.
| When the old primary returns it still believes it is the primary. Before applications reach it,
| run `valkeyduet rejoin` there.
ok    a promoted node that requires a replica refuses writes while it is alone
| this node is already a primary; it now accepts writes without a replica until it restarts (--solo)
ok    promote --solo lifts the requirement until the next restart
-- the default, for comparison
ok    without --require-replica: 4125 writes accepted in 22 s, the last 20 s with the link cut; none refused
keys on A 4125, on B 369 while cut: what A accepted alone exists on A only until the link returns
ok    verify says IDENTICAL after the link returned
```

- A stopped or killed replica closes its connection, and the primary refuses
  the next write. A replica that is merely out of reach is only missed after
  `min-replicas-max-lag` (10 s).
- Writes are accepted again once the replica is back and has reported. That
  time varied between runs and hosts (table).
- In the default mode the primary accepted everything during a 20 s cut. Until
  the link returned those writes existed on one node.

| | x86_64, Podman | x86_64, second run | arm64, Docker |
|---|---|---|---|
| First write refused after `stop`, kill, link cut | 143, 23, 10520 ms | 129, 25, 10662 ms | 105, 35, 9432 ms |
| Writes accepted again after the replica or the link returned | 959, 981, 56 ms | 67, 949, 55 ms | 795, 875, 508 ms |
| Default mode, writes accepted in 22 s (20 s of them cut) | 4125 | 4122 | 3078 |

### t07 persistence traps

What both nodes hold after the primary restarts, for each `--persistence`
setting, and what happens when the primary's data directory is emptied.

```text
-- --persistence none
ok    valkeyduet creates the container without automatic restart
ok    primary restarted by hand: it came back empty and the replica was emptied too, 1435 ms after the restart command returned (1000 keys gone from both)
a snapshot (BGSAVE) made by hand while it held 500 keys, then 7 other keys, then restart: A has 500 keys, B has 500 (now:1 exists on A: 0)
ok    a node without persistence still loads a dump.rdb it finds at start: 500 old keys came back, on both nodes
-- the default (--persistence aof)
ok    primary killed and started again 2 s after the last write: both nodes have all 1000 keys (full resync of the replica)
ok    primary restarted cleanly: both nodes have all 1000 keys (full resync of the replica)
-- --persistence rdb (snapshots only)
1000 keys, snapshot, 500 more keys: A has 1500, B has 1500
ok    primary killed and started again: it came back with the snapshot's 1000 keys and the replica, which had all 1500, was set back to 1000 as well (full resync)
ok    primary restarted cleanly (it saves on shutdown): both nodes have all 1500 keys (partial resync)
-- the primary's data directory is wiped (disk replaced, wrong volume mounted)
ok    the node refuses to start on a data directory without its role file (container state: stopped); the replica keeps its 1000 keys
| monotonic: x86 linux, kernel clocksource is kvm-clock, not using TSCvalkeyduet: /data/valkeyduet.conf is missing: this data directory is new or was wiped.
| valkeyduet: not starting. An empty primary makes its replica empty too.
| valkeyduet: run 'valkeyduet up' again to choose this node's role.
ok    way out: promote the replica, then `up --role replica` on the wiped node; it copied the 1000 keys back
```

- `none`: the restarted primary is empty and tells its replica to take a full
  copy of nothing (1435 ms after the restart on x86_64, 1322 ms on arm64).
- `none` with a `dump.rdb` in the data directory: Valkey loads it at start
  regardless of the `save ""` setting. For that reason `rejoin` moves its
  snapshot out of the way instead of copying it when persistence is off.
- `aof`: all keys back. The replica needed a full resync after either kind of
  restart of the primary.
- `rdb`: a killed primary returns with its last snapshot, and the replica,
  which had the newer keys, follows it back. A clean restart saves first, and
  the replica continued with a partial resync.
- A wiped data directory has no role file. The start script refuses and the
  container exits (five seconds after the start command the runtime called
  its state stopped on x86_64 and restarting on arm64), and the replica is
  untouched. In the x86_64 block the first quoted log line begins with
  `monotonic: x86 linux, kernel clocksource is kvm-clock, not using TSC`:
  Valkey printed that notice at its earlier start in this virtual machine
  without a line end, so the next line of the container log is glued to it.

The outcome of every check and every resync kind in this scenario was the
same on arm64.

### t08 replica stopped while the primary writes

```text
ok    --persistence aof: the primary served writes alone (20000 keys)
ok    status says DEGRADED
ok    replica has all 30001 keys 1934 ms after its container was started (full resync); stopping it had taken 417 ms
ok    verify says IDENTICAL
ok    --persistence rdb: the primary served writes alone (20000 keys)
ok    status says DEGRADED
ok    replica has all 30001 keys 57 ms after its container was started (partial resync); stopping it had taken 374 ms
ok    verify says IDENTICAL
```

- The primary serves alone in the default mode, and `status` says DEGRADED.
- The returning replica needed a full resync with `aof` and a partial one
  with `rdb`, on both hosts. A replica that loads its data from the
  append-only file does not continue where it stopped. With 30001 small keys
  the difference is small; with a large data set it is a full transfer.
- On arm64: 1824 ms with `aof` (full resync), 38 ms with `rdb`
  (partial resync).

### t09 verify

13 keys of every type, one with an expiry, one with bytes 00 and ff in its
name, one in database 1. Then eight differences are made directly on the
replica (after allowing writes on it for the test).

```text
ok    strings, a hash, a list, a set, a sorted set, a stream, a key with an expiry, a key with bytes 00 and ff in its name, a key in database 1: IDENTICAL: 13 keys
|   differs       h1
|   differs       s1
|   differs       s4   (string here, list on the peer)
|   differs       st1
|   differs       ttl1
|   differs       db1:other-db
|   only here     s2
|   only on peer  extra
| DIFFERENT: 13 keys here, 13 on the peer; 6 differ, 1 only here, 1 only on the peer
ok    verify on A finds all 8: changed string, hash field, set member, expiry, type, the key in database 1, the deleted key, the extra key
ok    verify on B with --ignore-ttl: the expiry difference is left out, here and peer are swapped
ok    verify --json says identical: false
ok    after the replica was rebuilt from an empty data directory, verify says IDENTICAL
```

The repair is the last line: remove the replica's container and data, `up`
again. The same 5 checks passed on arm64.

### t10 passwords

While `status`, `verify` and `switch` run in a loop, the test samples the
host's process list (`ps axww`) and both containers' (`podman top` or
`docker top`) and searches them for the shared secret and both admin
passwords.

```text
ok    no password in 133 samples of the host's process list and of both containers' while status, verify and switch ran
ok    none in the container definitions (inspect)
ok    none in the container logs or in `up --dry-run`
ok    config directory is 0700 and every file in it 0600
ok    without a password Valkey answers: NOAUTH Authentication required.
ok    the peer account is refused SET, CONFIG GET, CONFIG SET, FLUSHALL, REPLICAOF, ACL LIST, SHUTDOWN and a script that writes
ok    the peer account may read
```

On arm64 the same 7 checks passed, with 51 samples.

### t11 Quadlet

```text
ok    quadlet --dry-run prints a unit with the same command and volumes as `up`
ok    systemd started the generated unit
ok    the systemd-managed node follows the primary
ok    a write on A reaches the systemd-managed node
ok    switch works with the systemd-managed node
ok    verify says IDENTICAL
```

On the x86_64 host the replica's container was removed and started again by
systemd from the unit `quadlet` wrote (rootless Podman, a systemd user
session with lingering enabled). The unit was then stopped and removed by the
test. See the separate [two-guest reboot drill](../test/results/operations.md#rolling-reboot)
for boot-time role and data checks. The arm64 host validated the generated
content only. Starting it requires Podman and a systemd user session.

### t12 bundle and load

```text
| saved docker.io/valkey/valkey:9.2 to .work/image.tar
| image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
| platform   linux/amd64
| digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
| digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
| file       131787264 bytes, sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a
| checksum   .work/image.tar.sha256
| Copy both files and bin/valkeyduet to the other host, then run there: valkeyduet load image.tar
ok    bundle wrote the image file (131787264 bytes) and a checksum file that matches it
ok    bundle does not overwrite an existing file without --force
| checksum   ok (sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a)
| Loaded image: docker.io/valkey/valkey:9.2
| image      docker.io/valkey/valkey:9.2
| image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
| platform   linux/amd64
| digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
| digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
| digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
ok    load checked the file and loaded it; the image id is the one that was saved
| valkeyduet: .work/image.tar.cut does not match its checksum file.
ok    load refuses a file that does not match its checksum
ok    load refuses a file that has no checksum file next to it
```

`bundle` saves the image that is on the machine and writes a checksum file;
`load` compares, loads, and reports the image. Here the image was already
present, so this scenario shows the checks, not a host that lacks the image.
That case is `test/offline.sh` (below). On arm64 the file was 50994176 bytes,
close to the compressed size the registry lists for the arm64 image
(50973909 bytes), while the x86_64 file is about the 132 MB that
`podman images` lists for the unpacked image. The two runtimes evidently
write the layers differently; what is inside the files was not examined.

## Other checks

### t13 Conflicting startup and a damaged AOF segment

Run `test/scenarios.sh t13` on a disposable pair. A second `up` targets
an incorrect peer and must leave the live node configuration unchanged.
After one acknowledged value is present on both nodes, stop the primary
and append three invalid bytes to its incremental log. Startup must fail
before serving. Compare the damaged file's SHA-256 before and after startup
and read the original value on the replica. Neither copy may change.

### t15 to t17 Routing, refused writes, and a rejoin under load

These came after the two release runs above. The numbers are from
[one run on the arm64 host](../test/results/routing-arm64-docker.log). The lost
probe in t15 is newer and has [its own run](../test/results/lost-probe-arm64-docker.log).

- **t15** asks two `valkeyduet serve` processes (`--interval 0.5`) for the role
  of each node through a `switch`, a primary that refuses writes, a frozen
  primary, a stopped primary and a manual promote. After the promote command
  returned, the new primary answered 200 within 112 ms. After 20 s with a peer
  that did not answer, 2 `valkey-cli` processes ran on the other node.
  Before that, a `serve` with the default interval of 2 s has the `valkey-cli` of
  one probe killed, three times. `/primary` was away from 200 for 121, 102 and
  103 ms. The same check against
  [the version before](../test/results/lost-probe-before-arm64-docker.log) fails
  with 2097, 2123 and 2057 ms.
- **t16** makes `/data` unwritable and runs a snapshot, so that Valkey refuses
  every write with `MISCONF`. `check` and `status` must say so on both nodes.
  The same with `maxmemory`.
- **t17** leaves a client running on the old primary (`INCR` as fast as one
  connection allows) while `rejoin --yes` runs. The last acknowledged number
  was 96033, and the snapshot held 96033. The client then got `READONLY`. With
  the version before this change, the same scenario had 48805 acknowledged and
  35206 in the snapshot.

### t18 The only remaining primary restarts

The replica's server is removed and the primary restarts, once with the
append-only file and once with snapshots only. The primary stays down until
`up --alone` with an isolation record, and again after the next stop. The same
is repeated on a promoted node. There the old primary also tries `--alone` and
is refused, because the new one answers. A new empty replica and `rejoin` end
the two parts. No numbers of this scenario are used here.

### t19 Both copies are lost

A pair with 1004 keys in two databases, one of them about to expire, is saved with
`BGSAVE` and removed with its volumes. `up --restore` makes a new primary from the
file, once with the append-only file and once with snapshots only. The scenario
checks the number of keys, a binary value, an expiry time, the owner and mode of the
files, a new replica, and a restart. Refused with an empty volume afterwards: a peer
that answers, half a file, a missing last byte, one changed bit, a text file, and a
file with RDB version 999. A volume with other data is refused and keeps them. One
restore is killed half way: `up` refuses the volume and a second `--restore`
completes. At the end the restored node rejoins after a promote, and the snapshot
that `rejoin` kept is restored into another new pair.

### The load balancer examples (`test/routing.sh`)

This script runs the files in `examples/routing/` and prints every address,
port, path and name it replaced.

- **haproxy** starts two nodes, two `serve` with their default intervals and
  one HAProxy. New writing connections run all the time. The log says when the
  last write was accepted by the old primary and the first by the new one. The
  steps are a `switch`, a stopped primary with a manual promote, the return of
  that node, and two primaries that cannot see each other.
- **keepalived** joins two network namespaces and runs one keepalived in each.
  `/primary` comes from a small server in `test/balancer.py`, so this part says
  nothing about `serve`. A monitor reads both sides about every 50 ms and
  records who has the address. To cut the link, each side sends to a hardware
  address that nobody has. The interfaces stay up, as they do behind a switch.
- **systemd** checks the unit with `systemd-analyze verify` and starts it in a
  user session, without a node first and then with one.

All three passed in CI ([times and limits](routing.md#what-was-tested),
[logs](../test/results/README.md)).

### Data in a host directory (`test/hostdir.sh`)

The scenarios keep the data in named volumes. The README's quick start uses a
host directory (`--data /srv/valkeyduet`), which with rootless Podman on an
SELinux host needs the `:Z` label that `up` adds. Logs:
[x86_64](../test/results/0.1.0-x86_64-podman-hostdir.log),
[arm64](../test/results/0.1.0-arm64-docker-hostdir.log).

```text
# SELinux: Enforcing
# image: docker.io/valkey/valkey:9.2, id sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa, linux/amd64, digest docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91 docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
# server: A Valkey 9.2.2, B Valkey 9.2.2, build e1fde3e9bfd988f7, as the container sees its system: Linux 5.14.0-687.10.1.el9_8.0.1.x86_64 x86_64
== node B on a host directory
  the data mount as `up` passes it to the runtime: -v .work/data-b:/data:Z
  | node up as replica of 10.94.0.11:6379 in 1568 ms (10000 keys)
  ok    up with --data as a host directory started the replica and it copied the 10000 keys
  ok    status HEALTHY on both nodes
  ok    verify says IDENTICAL
  the directory on the host: owner 100998:1000, mode 755, SELinux context system_u:object_r:container_file_t:s0:c153,c400; 2 entries visible to the user who started it
  inside the container: appendonlydir valkeyduet.conf (owner of /data: valkey, mode 755)
== the container is removed and created again on the same directory
  | node up as replica of 10.94.0.11:6379 in 2479 ms (10100 keys)
  ok    up found the role and the data in the directory: B is a replica again and has its old keys and the 100 written meanwhile (full resync)
  ok    verify says IDENTICAL
== a role change is remembered in the directory
  | switched in 2 ms: the peer is now the primary (it was 0 bytes behind when the switch began)
  | the old primary follows it again after 2 ms (partial resync)
  ok    switch: the host-directory node is the primary
  ok    a write on the host-directory node reaches A
  | NOTE: this data directory already had a role. The node started as a primary, not as --role replica.
  |       --role counts on the first start only; later the role changes with switch, promote and rejoin.
  | node up as primary in 726 ms (existing data, 10101 keys)
  ok    container removed and created again with --role replica: the directory says primary, and it is the primary, with all 10101 keys
  ok    verify says IDENTICAL
== result: 9 ok, 0 failed
```

- On the x86_64 host the directory belongs to the container's Valkey user
  after the first start, which on the host is a sub-id of the user who
  started it (owner 100998 in this run), and it carries the SELinux label
  `container_file_t` with the container's categories. It is still listed by
  the user who started the node (mode 755). The test removes it with
  `podman unshare rm -rf`.
- A node recreated on the same directory comes back in the role the directory
  holds, whatever `--role` says, and says so.

### The operator's sequence (`test/walkthrough.sh`)

The sequence of [examples/README.md](../examples/README.md), run on the rig;
the answers quoted there come from
[this log](../test/results/0.1.0-x86_64-podman-walkthrough.log).

### A host without the image (`test/offline.sh`)

The image is saved with `bundle`, removed from the host, loaded with `load`,
and a pair is started from it. Logs:
[x86_64](../test/results/0.1.0-x86_64-podman-offline.log),
[arm64](../test/results/0.1.0-arm64-docker-offline.log).

```text
== bundle
  | saved docker.io/valkey/valkey:9.2 to .work/valkeyduet-image.tar
  | image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
  | platform   linux/amd64
  | digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
  | digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
  | digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
  | file       131787264 bytes, sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a
  | checksum   .work/valkeyduet-image.tar.sha256
  | Copy both files and bin/valkeyduet to the other host, then run there: valkeyduet load valkeyduet-image.tar
  ok    bundle wrote the file in 608 ms
== the image is removed from this host
  ok    neither the name nor the id is known to the runtime any more
  | valkeyduet 0.1.0
  | python     3.9.25
  | runtime    podman version 5.8.2
  | container  vd-none: not found
  | image      docker.io/valkey/valkey:9.2: not on this host
== load
  | checksum   ok (sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a)
  | Loaded image: docker.io/valkey/valkey:9.2
  | image      docker.io/valkey/valkey:9.2
  | image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
  | platform   linux/amd64
  | digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
  ok    load brought the image back in 1199 ms; its id is the one that was saved
== a pair started from the loaded image
  ok    two nodes started (primary in 1891 ms, replica in 1624 ms)
# image: docker.io/valkey/valkey:9.2, id sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa, linux/amd64, digest docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
# server: A Valkey 9.2.2, B Valkey 9.2.2, build e1fde3e9bfd988f7, as the container sees its system: Linux 5.14.0-687.10.1.el9_8.0.1.x86_64 x86_64
  ok    status says HEALTHY
  ok    verify: IDENTICAL: 1000 keys
  ok    switch works
  | valkeyduet 0.1.0
  | python     3.9.25
  | runtime    podman version 5.8.2
  | container  vd-a
  | image      docker.io/valkey/valkey:9.2
  | image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
  | platform   linux/amd64
  | digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
  | server     Valkey 9.2.2
== result: 7 ok, 0 failed
```

After the load Podman lists one digest for the image, `sha256:b47b071e…`,
which is neither of the two it was pulled by; the image id is the same as
before. Docker Desktop showed the same digest as before. On both
hosts the file was made and loaded by the same runtime on the same machine;
carrying it to another machine was not measured.

## Supplementary check

Not part of `test/scenarios.sh`; run once by hand on the arm64 host
(2026-12-10T18:25:19Z, log
[`dev-arm64-docker-extra-config.log`](../test/results/dev-arm64-docker-extra-config.log)).
Both nodes were started with `--extra-config` naming a file with one ACL user
limited to keys `app:*` and one ordinary setting.

- The user could log in on both nodes. On the primary it could write
  `app:k` and was refused another key (`NOPERM No permissions to access a
  key`) and `CONFIG GET`. On the replica its write got `READONLY`.
- A user created at run time on the primary with `ACL SETUSER` did not appear
  on the replica, and was gone from the primary after a restart.

## Earlier runs

Before the two release runs, the scenarios ran several times on the arm64 host
while they were being written ([list](../test/results/README.md#earlier-runs)).
Two complete passes, both 80 ok and 0 failed (t01 to t11, before t12 and the
version checks existed): `dev-arm64-docker-run1.log` in 740 s and
`dev-arm64-docker-run2.log` in 739 s. In those two runs the 15 s cut of t05
with `repl-timeout 10` took 1623 ms and 1497 ms, and in
`dev-arm64-docker-t05-t06.log` it took 43 ms.

## Seen along the way

Things that cost time during development.

- **Valkey's default `repl-diskless-sync-delay 5`** made every replica start
  wait 5 s (t01, last line). A pair has one replica, so valkeyduet sets 0.
- **A one-sided cut is not a cut on Docker.** Disconnecting only one
  container from the link network left the other one's link address reachable
  through the host. In one development run
  (`dev-arm64-docker-t03-t05-t06.log`) the replica reconnected that way, from
  the bridge's gateway address, and received data during the "cut": both cuts
  ended with "no resync" after about 44 ms. The rig now takes both nodes off
  the link network, and t05 fails if the replica has the data before the link
  is back.
- **`valkey-cli` prints an empty line after an error reply** when its output
  is a pipe. A test client that counted one line per reply slipped by one
  after each `READONLY` and reported 18 acknowledged writes as missing that
  had never been acknowledged. The client now frames every batch with an
  `ECHO` mark.
- **`valkey-cli` appends `(1.01s)` to slow replies** in its `--no-raw`
  output, and retries a failed connection once per command without printing
  anything on standard output. The tool's parser handles both.
- **`valkey-cli` 9 reads the password from `VALKEYCLI_AUTH`**; `REDISCLI_AUTH`
  still works. The tool sets both, inside the container only.
- **A node without persistence loads a leftover `dump.rdb`** (t07).
- **A node that loads an append-only file starts a new replication history.**
  Its replica, or its primary, has to send or receive a full copy (t07, t08).
- **`DEBUG` is refused by Valkey itself** (`enable-debug-command` is off by
  default) before the ACL is asked, so it says nothing about the peer
  account. t10 uses other commands (`dev-arm64-docker-t07-t11.log` shows the
  check that failed for this reason).
- **`docker rm -f -t 20` is not valid on Docker** (`-t` belongs to `stop` and
  to Podman's `rm`). The tool's `down` runs `stop -t 60`, then `rm -f`.
- **`docker pull` hung without output** on the arm64 host while Docker
  Desktop's credential helper did not answer. Pulling with an empty client
  configuration (`DOCKER_CONFIG` pointing to a directory with `{}` in
  `config.json`) worked. This concerns the host, not valkeyduet.
- **Podman lists a digest of its own for a loaded image.** After `load`,
  Podman listed `sha256:b47b071e…` for the image: next to the two it was
  pulled by when the image was already on the host (t12), and alone when it
  was not (`test/offline.sh`). So the digest lines do not say where an image
  came from. The image id identifies the content, which is why `version`,
  `bundle` and `load` print the id first.
