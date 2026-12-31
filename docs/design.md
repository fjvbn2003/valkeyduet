# Design notes

Numbers in this file come from one run of `test/scenarios.sh`; the full output
and the test host are in [scenarios.md](scenarios.md). Statements about
Sentinel and about Valkey Cluster were not measured here and are marked as
general knowledge.

## Layout

```
        server 1                                   server 2
 +--------------------------+                +--------------------------+
 | container "valkeyduet"   |      6379      | container "valkeyduet"   |
 |  valkey-server (primary) | -------------> |  valkey-server (replica) |
 |   accepts writes         |  replication   |   read-only copy         |
 +--------------------------+                +--------------------------+
   data: /data (AOF, snapshots, role file)     data: /data
   ~/.config/valkeyduet/NAME                   ~/.config/valkeyduet/NAME
     admin.pw  secret  node.conf  duet.env  cli.sh  init.sh  start.sh
```

One container per server, nothing else: no Sentinel, no proxy, no agent, no
third node. One TCP port crosses the link. The optional
[witness](witness.md) adds an agent per server and a third machine.

The `valkeyduet` command runs on a node. It reaches the local server and the
peer through `valkey-cli` inside its own container: the local server as the
`default` user, the peer as the restricted account `valkeyduet`.

## Why one primary, one replica, and a human

Open-source Valkey has no two-way replication. A key lives on one primary and
is copied, asynchronously, to replicas. So a pair is a primary and a replica,
and the question is who decides when the replica takes over.

With two nodes, nobody can decide that safely by machine. When the replica
stops hearing from the primary it cannot tell "the primary is dead" from "the
link is down and the primary is still serving its clients". Promoting in the
second case gives two primaries that both accept writes, and one side's writes
are thrown away later. Majority voting solves this, and a majority of two is
two.

- [Sentinel](https://valkey.io/topics/sentinel/) (outside these tests)
  requires a configured quorum to declare the primary down. Failover
  authorization also requires at least a majority of all Sentinels.
  Setting quorum to one cannot let a single survivor of a pair authorize
  a failover. The documentation recommends three or more independent
  Sentinel processes.
- Valkey Cluster (general knowledge, not measured here) needs a majority of
  primaries to authorise a failover, which means at least three primaries.

valkeyduet therefore does not automate the decision. The operator chooses an
action based on the state of the pair.

| Situation | Command | Loses writes? |
|---|---|---|
| Both nodes up, you want the other one to be primary | `switch` | No (t02) |
| The primary is gone | [Manual promotion](recovery.md) on the replica | Possibly: whatever the replica had not received (t03) |
| The old primary is back | `rejoin --yes` on the old primary | Everything only the old primary has; a snapshot is kept (t04) |

## The server settings and why

`up` writes `node.conf` and the server reads it on standard input at every
start. Only the role is remembered elsewhere (next section).

| Setting | Why |
|---|---|
| `appendonly yes` (`--persistence aof`, the default) | A primary that restarts must come back with its data, because the replica copies whatever the primary has. Measured in t07: with the append-only file a killed primary came back with all 1000 keys; with snapshots only it came back with the last snapshot and the replica was set back to it; with no persistence it came back empty and emptied the replica. |
| `repl-diskless-sync-delay 0` | Valkey waits 5 s before a full copy so that several replicas can share it. A pair has one replica. Measured in t01: `up` of an empty replica took 1664 ms with 0 and 5675 ms with Valkey's default on the x86_64 host, 1759 ms and 6852 ms on the arm64 host. |
| `repl-timeout 10`, `repl-ping-replica-period 2` | Valkey's default is 60 s of silence before a node gives up on the link. See "The 10 second timeout" below. |
| `repl-backlog-size 64mb` | The primary keeps this much of its write stream for a replica that was away. A replica that returns within it gets only what it missed; beyond it, a full copy. Valkey's default is 10mb. Measured in t05 with 1mb: 3 MB written during a 15 s cut forced a full resync. |
| `repl-backlog-ttl 0` | By default a primary drops the backlog an hour after its last replica left. With 0 it keeps it, so only the size decides. |
| `min-replicas-to-write 1`, `min-replicas-max-lag 10` (`--require-replica` only) | The primary refuses writes when no replica has reported within the last 10 s. See "The two write-safety settings". |
| `replica-announce-ip`, `replica-announce-port` (`--announce`) | After a switch the old primary follows the address under which it knew its replica. Behind NAT or rootless Podman's port forwarding that address is not the replica's real one unless the replica announces it. |
| `user default on >... ~* &* +@all` | The local admin, a random password per node. |
| `user valkeyduet on >... %R~* -@all +@read +eval_ro +select +info +ping +echo +psync +replconf +failover +config\|rewrite`, `primaryuser`, `primaryauth` | The account the other node uses: replicate, read, and the two commands `switch` needs. See [SECURITY.md](../SECURITY.md). |

### The 10 second timeout

Measured in t05. The link was cut for 15 s and for 75 s while the primary took
writes, then reconnected. The cells give the time until the replica was
complete after the link returned, on the x86_64 host and on the arm64 host:

| | 15 s cut | 75 s cut |
|---|---|---|
| `repl-timeout 10` (valkeyduet) | both nodes had dropped the connection; 4383 ms and 347 ms, partial resync | the same; 304 ms and 948 ms, partial resync |
| `repl-timeout 60` (Valkey's default) | neither node had noticed: the replica still called its link up; 655 ms and 183 ms over the old connection, no resync | both nodes had dropped the connection; 44606 ms and 4049 ms, partial resync |

After the 15 s cut the setting did not decide how fast the pair healed. With
10 s the replica has to reconnect, and the time that took differed between
the hosts and, on the arm64 host, between runs: 4383 ms and 5374 ms in the two
runs on the x86_64 host, 347 ms on the arm64 host, and 1623, 1497 and 43 ms in
three earlier runs there
([scenarios.md](scenarios.md#t05-link-cut-for-15-s-and-75-s)). With 60 s the
old connection survived the 15 s cut and carried on by itself. After the 75 s
cut the 60 s setting was the slower one in all six runs that are kept; on the
x86_64 host it took 44606 ms and 44611 ms. Each case ran once per run, and the
reasons were not isolated.

What the setting changes reliably is what the nodes know. With 60 s the
replica reported `master_link_status:up` through a 15 s cut while it received
nothing; with 10 s it reported the link as down, which is what `promote` shows
to the person deciding. `status` makes its own checks (a direct connection to
the peer, and the canary with its own timeout), so it should not depend on
this setting; it was only run during a cut with the 10 s setting.

## How a node remembers its role

Valkey itself keeps the role in its config file (`replicaof`) and changes it
at run time with `REPLICAOF` or `FAILOVER`; the change is lost at the next
restart unless the config file is rewritten. A container is always restarted
with the arguments it was created with. A node that was created as primary,
later became a replica, and then restarts must not come back as a primary.

The current entrypoint checks the stored role on every launch. A fresh
primary consumes its bootstrap marker before serving. A saved primary
requires the peer to identify as a disconnected replica of this advertised
address with no downstream replicas, active synchronization or failover.
An existing volatile primary stays down. Snapshot-only primary restarts
require a valid RDB checksum and matching replication history. Comparing
offsets as decimal strings avoids losing precision above 2^53. AOF starts
require a regular manifest and a successful `valkey-check-aof` on that
manifest and its segments. The generated settings refuse truncated tails.
The check reads the full log and can add startup I/O. A structurally valid
log can still lack recent writes or be an older copy. Confirm the recovery
point against independent records before allowing replication to resume.

The role lives in the data directory, in `/data/valkeyduet.conf`.

- `up` writes it once, in a throwaway container, from `--role`. If the file
  exists, `--role` is ignored and `up` says so.
- The container's command (`start.sh`) keeps only the `replicaof` line of that
  file and starts `valkey-server /data/valkeyduet.conf -`, with every other
  setting arriving on standard input from `node.conf`. The settings cannot
  drift from what `up` was given.
- `switch`, `promote` and `rejoin` end with `CONFIG REWRITE`, which makes
  Valkey write the new role into that file. Measured in t02: after a switch
  both containers were restarted and the exchanged roles were still in place.
- If the file is missing, the node does not start. A data directory without
  it is either new (then `up` creates it) or was wiped, and a wiped primary
  that starts is an empty primary whose replica copies the emptiness. Measured
  in t07: the wiped primary's container did not come up, with "not starting" in its log, and
  the replica kept its 1000 keys.

`CONFIG REWRITE` writes all current settings, so between a role change and the
next start the role file also holds the shared secret (see SECURITY.md).

## status

`status` reads `INFO` from both nodes and reports each node's role, whether
the replica's link is up, and how many bytes the replica is behind (primary's
`master_repl_offset` minus the replica's `slave_repl_offset`).

It does not stop at what the two nodes say about the link. On the primary it
sends a message (`PUBLISH` to a channel nobody listens to), which travels the
replication stream like a write but leaves no key behind, and then calls
`WAIT 1`. The time printed runs from just before the message until the replica
has acknowledged it. On the replica, where it may not write, it reads the
primary's current offset and waits until the local offset has reached it.

That message would arrive even if the primary refused every write, because
`PUBLISH` is not subject to the refusal. So on the primary `status` and `check`
first run a script that declares no flags and does nothing (`#!lua` and
`return 1`). Valkey applies the same checks to it as to a write (`MISCONF`,
`OOM`, `NOREPLICAS`, `READONLY`). It stores nothing and sends nothing to the
replica. INFO alone cannot answer this: whether a failed save stops writes
depends on `stop-writes-on-bgsave-error`. The peer account may not run such a
script, so for the peer only the failed save and the memory limit are known.

`status` exits 0 only when there is one primary, one replica, the link is up,
the last saves succeeded, the primary accepts writes and the canary arrived.
Two primaries, no primary, an unreachable peer and a role change in progress
are each named.

## switch

`switch` can be run on either node. It

1. asks both nodes and refuses unless there is exactly one primary, one
   replica following it with the link up, and the primary sees that replica
   as online;
2. checks that the address under which the primary knows the replica leads
   back to the replica (it compares the replica's run id through that
   address). If not, it stops and asks for `--announce`;
3. sends `FAILOVER TO host port TIMEOUT ms` to the primary. Valkey then holds
   writes, waits until the replica has everything, hands over, and turns the
   old primary into a replica of the new one. If the replica has not caught up
   within the timeout (`--timeout`, 10 s), Valkey gives up and nothing has
   changed;
4. runs `CONFIG REWRITE` on both nodes so that the roles survive a restart;
5. waits for the old primary's link to the new primary.

This is the only command that changes the other node.

Measured in t02 with a client writing as fast as one connection allows: no
acknowledged write was missing afterwards, the old primary continued with a
partial resync, and the client's longest wait between two acknowledged writes
was 131.3 to 675.8 ms in three loads with eight switches on the x86_64
host and 475.5 to 996.3 ms on the arm64 host. On an idle pair four switches
took 1, 1, 3, 1 ms and 3, 88, 4, 100 ms. The difference is the wait for
the replica to report its position, which it does once a second (general
knowledge about Valkey's replication; the cause was not isolated, and the
tool does not shorten it). During the hold the client's write
blocks; when the hold ends the old primary answers it with `READONLY`, and the
client has to send it to the other node.

valkeyduet does not move a virtual IP. Clients need both addresses and must
retry on the other node when they get `READONLY`, or they connect through a
load balancer that asks `serve`.

## promote

Use the [manual recovery procedure](recovery.md). Previewing the operation
issues a code bound to this candidate, its running Valkey instance, its
replication history and position, the configured peer and the write policy.
The CLI checks for a network outage, rejects a live replication link or
failed login, then checks again before changing roles. It validates the
local state and sends `REPLICAOF NO ONE` and `CONFIG REWRITE` on the same
connection. If any command fails, inspect both roles before retrying.

Prevent the former primary from restarting or serving clients independently.
The incident ID records an operator's decision. It cannot stop a process.
New containers have no automatic restart. New units use `Restart=no` and
have no target for boot. A runtime start uses the generated entrypoint.
A superseded primary must be opened using `up --for-rejoin` for local
inspection. Older scripts and direct administrator commands can still
bypass these checks.

With `--require-replica` a promoted node has no replica and refuses writes
(t06). Supplying `--solo` in both steps relaxes that policy until restart.

## rejoin

`rejoin` runs on a node that should give up being a primary and follow the
peer. Before it changes anything it shows what will be lost:

- if both nodes share a history and the positions can be compared, how many
  bytes of changes this node has that the peer never received;
- a key by key comparison (the same as `verify`): how many keys exist only
  here, how many differ, and their names up to `--limit`.

Without `--yes` it stops there. With `--yes` it

1. holds writes on this node with `CLIENT PAUSE ... WRITE`. An `OK` given after
   the snapshot would be for a write that exists nowhere afterwards. A held
   client is answered with `READONLY` once the node is a replica. The hold ends
   by itself if the command is killed (`--wait` plus 60 s). If writes were
   already paused and `rejoin` stops, they stay paused;
2. has Valkey write a snapshot (`BGSAVE`) and keeps it as
   `/data/valkeyduet-backup/before-rejoin-<time>-<nonce>.rdb`. With
   `--persistence none` the file is moved rather than copied, because a node
   without persistence still loads a `dump.rdb` it finds at start (t07);
3. checks that the save counter advanced and the retained file passes
   `valkey-check-rdb`, then rechecks both process IDs, histories and roles,
   and that nothing was written since the snapshot (no later save, no change).
   Only then does it run `REPLICAOF peer` and `CONFIG REWRITE`. A disconnected
   replica also needs explicit confirmation before changing its upstream.
4. waits for the link and reports whether the peer sent everything (full
   resync) or only the difference.

Measured in t04: in all three cases (old primary killed and restarted; link
cut with no write on the old primary; link cut with 20 writes on it) the
rejoin was a full resync. The snapshot loaded in a scratch server and
contained the discarded keys. Nothing merges the snapshot back; that is a
decision about your data. To look inside, load the file in a scratch server,
as the scenario does. If both copies are lost, `up --restore` makes a new
primary from it.

## up --restore

The steps for operators are in [recovery.md](recovery.md#both-copies-are-lost).
All of them run in one throwaway container, before the node exists:

1. The directory has to be empty and the peer unreachable. The start script asks
   the peer again.
2. The file arrives on standard input. No mount, owner or mode of the original is
   involved. Its size and `valkey-check-rdb` are checked.
3. A temporary Valkey with the settings of the node, but without a TCP port, loads
   it. `valkey-check-rdb` 9.2.2 accepts a file with a version that the server then
   refuses, so only this step shows what can be loaded.
4. With the append-only file, that server writes one (`CONFIG SET appendonly yes`),
   because Valkey ignores `dump.rdb` when it is on.
5. The files are written to disk, and the directory is checked again. A node that
   was started on it in the meantime is left alone.
6. The files are moved into place and the role file is written last. Until then
   `up` refuses the unfinished copy. After Ctrl+C the directory is empty.

The start script also refuses a restored directory with another `--persistence`
than the one it was restored with. Valkey would start empty.

After the start, `rdb_last_load_keys_loaded` of the running server is compared with
the count of the temporary one. Clients do not change this value. Keys that expired
between the two counts are allowed for.

## serve

[routing.md](routing.md) describes the answers. The reasons behind them:

- Each node has its own polling thread, and a request only reads the last
  results. The number of processes in the container does not depend on the
  number of requests. A peer that hangs costs its own thread a timeout and does
  not make the answer about this node old. Killing `podman exec` does not end
  the process inside the container, so these probes also run under `timeout`
  there.
- Both threads wait for the same ticks of the monotonic clock, so the two
  offsets behind the lag are read close in time.
- One failed probe of this node is enough for 503. The balancer decides how many
  failures it wants (`fall`). The lost probe is repeated at once, so that a client
  that died does not leave a healthy node at 503 for a whole interval. The 503
  stands until the new answer is in. For the peer it is the other way round: once
  seen as a primary, it counts as one until that answer is stale.
- Two nodes cannot settle who is right when they lose each other. `serve` says
  what this node knows and leaves the decision to the person who promotes.

## verify

The check begins with `INFO` from two distinct server processes. For each
connection, it checks the same process, role, replication ID and per-database
key counts before and after scanning. It rejects a missing Keyspace section,
an incomplete reply or a repeated cursor. Each database must yield as many
distinct keys as it advertised. A duplicate key from
[SCAN](https://valkey.io/commands/scan/) is allowed when its digest agrees.

Each read-only `EVAL_RO` call requests one page with `COUNT 1000`, a hint.
Keys come back in hex so arbitrary bytes survive transport. The tool holds
one digest per key on each side and compares database number, key, type and
a SHA-1 digest of the value and expiry. These are checks for accidental
differences. A matching digest is not cryptographic proof.

- Hash fields include their absolute millisecond expiry from
  [HPEXPIRETIME](https://valkey.io/commands/hpexpiretime/) on Valkey 9.
  The script requests up to 128 fields at a time. `--ignore-ttl` excludes
  field and key expiry. An unsupported command fails the pass.
- Hashes and sets use a stable order. Lists, sorted sets and stream entries
  preserve their order. [XINFO STREAM FULL COUNT 0](https://valkey.io/commands/xinfo-stream/)
  returns the complete stream and group state. The comparison includes the
  last generated ID, maximum deleted ID, number added, each group's last
  delivered ID, consumers, pending IDs, owners and delivery counts. It omits
  consumer activity times, delivery timestamps and lag estimates.
- These scripts can delay normal service. Even one page may contain a very
  large object. Pause writes and consumers and budget for the full scan.

The nodes are sampled independently. Writes that preserve key counts can
escape observation. A match is compatible with unreplicated data loss on
both machines. Review acknowledged operations and role health separately.
`verify` is read-only. Before repairing a difference, preserve both copies
and follow the [recovery procedure](recovery.md).

## The two write-safety settings

Replication is asynchronous in both. What differs is what the primary does
when it has no replica.

| | default | `--require-replica` |
|---|---|---|
| Replica stopped or killed | primary keeps accepting writes | first write refused 143 ms after the stop and 23 ms after a kill on the x86_64 host, 105 ms and 35 ms on the arm64 host |
| Link cut, replica alive | primary keeps accepting (t06: 4125 and 3078 writes in 22 s, none refused) | writes accepted for about 10 s more (`min-replicas-max-lag`), then refused: first refusal 10520 ms and 9432 ms after the cut |
| Primary dies after the link broke | every write acknowledged after the break is lost (t03, killed 2 s after the break: 417 of 976 acknowledged writes, and 286 of 654) | the writes of those first seconds are lost (t03, killed 15 s after the break: 2019 writes, and 1482), later ones were refused |
| Replica promoted while alone | accepts writes | refuses writes unless `--solo` is confirmed |
| Error the client sees | none | `NOREPLICAS Not enough good replicas to write.` |

`--require-replica` trades availability for a bound on how much can be lost:
with it, one node being down stops writes on the pair. It is not synchronous
replication. A client that needs to know that one particular write reached the
replica calls `WAIT 1 <ms>` after it and treats 0 as "not confirmed" (t03: no
write confirmed this way was lost on either host; one client then wrote
6528 to 6701 writes per second instead of 14666 to 15004 on the x86_64 host, and
683 to 809 instead of 1480 to 1666 on the arm64 host).

In this document "the x86_64 host" and "the arm64 host" are the two test
hosts described in [scenarios.md](scenarios.md#test-hosts); the numbers come
from the two release runs listed there.

## What valkeyduet does not do

- No automatic failover without the optional [witness](witness.md), no fencing, no virtual IP. `serve` tells a load
  balancer the roles; it does not move clients itself.
- No TLS between the nodes (see SECURITY.md).
- No repair of single keys. `verify` reports; a replica is rebuilt by copying.
- No merge of a discarded primary's data. `rejoin` keeps a snapshot.
- No Sentinel or Cluster mode, no more than two nodes.
