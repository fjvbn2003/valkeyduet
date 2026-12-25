# Automatic failover with a third small machine

[한국어](witness.ko.md) · [Manual recovery](recovery.md) · [Load balancers](routing.md) · [Design notes](design.md) · [Overview](../README.md)

**Experimental and optional.** Without it valkeyduet works as before: a person
decides. With it, a small third machine, the witness, decides which node may be
the primary, and an agent beside each Valkey node carries that out.

Two nodes cannot tell a dead peer from a cut link. A third machine that is
reached over other paths can break the tie. The witness holds no Valkey data. It
keeps one small file.

## When to use it

- You have two servers and a third machine that shares neither power nor storage
  with either of them. It can be small.
- An outage of about 15 s is better for you than waiting for a person. Measured
  here in 12 kills of the primary: 14.5 to 14.8 s without an accepted write, median
  14.7 s. All parts ran on one machine.
- You can live with the [writes that can still be lost](#writes-that-can-still-be-lost).

Do not use it if the third machine would be a VM on one of the two servers, or a
VM that is restored from snapshots. If you can run three data nodes, use Sentinel
with three machines instead. It is older and used by many more people.

## How it works

The witness stores one record per pair: a generation number, a mode, the primary,
and the Valkey processes that were last seen. Every change names the generation it
replaces and raises it by one. Two requests for the same generation cannot both
succeed. The witness never changes the record by itself, and nothing in it expires.

| Mode | The primary | The other node |
| --- | --- | --- |
| `PAIR` | Accepts writes only while the replica answers. | May take over, but only the process that was recorded. |
| `SOLO` | Accepts writes alone. | May not take over. Its data can be old. |
| `SWITCHING` | A planned switch is under way. | Neither node may take over or go on alone, unless the other Valkey was restarted. |

In `PAIR` the primary runs with `min-replicas-to-write 1` and
`min-replicas-max-lag 5`. This is the **write gate**. It is closed in the
configuration file and opened only at run time, in `SOLO`. A primary that lost
everybody stops accepting writes without the help of an agent.

A Valkey process always starts read-only and attached to nothing. The agent gives
it a role after it has read the record. A restarted primary may have lost the last
second of its file, so it does not go on as the primary.

When the primary is silent for 5 s, the agent of the replica

1. detaches the replica, which from then on confirms nothing,
2. asks the witness for the primary role,
3. waits 10 s from the detachment, so that the gate of the old primary closes,
4. makes the node the primary.

In `PAIR` the agent of the primary asks for word from the replica or the witness all
the time. Without any for 5 s it closes the node to clients. It does not trust the
lag that Valkey reports, because that is a difference of wall clocks and because an
acknowledgement can be late. An acknowledgement counts only as far back as the write
that it names. A closed node opens again only after an answer to a question that was
asked later. A pause of the whole machine that lasts more than about 5 s therefore
closes the node for a moment, and its clients have to connect again.

## What it needs

- Both nodes on Docker or Podman, started by `valkeyduet up --witness` or
  `quadlet --witness`, with `--persistence aof` and `--announce`. The address in
  `--announce` must be the one in `--peer` on the other node.
- `bin/duetwitness` and `bin/valkeyduet` of the same version in one directory on
  both servers. On the witness only `bin/duetwitness`.
- Python 3.6 or later on all three machines. Nothing else.
- One TCP port on the witness, 8010 by default, reachable from both servers over a
  path that does not depend on the link between them. The agents take its IP address,
  not a name, because a name lookup has no time limit.
- Exactly one replica. A second replica could confirm writes in place of the first.
- Exactly one agent per node. A second one for the same container is refused if the same
  account starts it. Another account could still do it.
- The same `--max-lag` of `up` and `--wait` of `node` on both servers. `--wait` of each
  agent must be at least 3 s longer than `--max-lag` of the *other* server. Otherwise
  there is no `PAIR` and no switch, and `duetwitness status` shows `wait_too_short`.
- Something that starts the container after a reboot of the server, if you use Podman or
  the Quadlet unit. Docker does it by itself. Podman has no daemon that would. Until the
  container runs again, `duetwitness status` shows `SOLO`. This was not tested.
- No role changes by other means. `REPLICAOF`, `FAILOVER` or `CONFIG SET
  min-replicas-to-write` in an admin session bypass the record. The agent puts the
  node back in line with the record at its next look, but a write may be lost by then.

## Set it up

The example uses 192.0.2.11 and 192.0.2.12 for the servers and 192.0.2.13 for the
witness.

**1. Keys.** Make them once, move each file to its machine over a private channel,
keep mode 0600 and delete the copies.

```sh
bin/duetwitness keygen --cluster orders --out keys
```

| File | Goes to |
| --- | --- |
| `witness.keys` | the witness. To serve several pairs, put the lines of their files into one |
| `a.key` | server 1 |
| `b.key` | server 2 |
| `operator.key` | the people who may run `init`, `switch` and `force` |

**2. The witness.** The default address is loopback. Give it one private address.
A wildcard address is refused.

```sh
bin/duetwitness witness --keys witness.keys --listen 192.0.2.13:8010
```

**3. The nodes.** For an existing pair, take a backup, note which node is the
primary, stop the applications and run `bin/valkeyduet down` on both servers first.
The data stays. Use the same data directory, secret and addresses as before. For a new
pair make the secret once and copy the file to both servers:

```sh
(umask 077; set -C; bin/valkeyduet secret > duet.secret)
```

A pair that ran with `--persistence rdb` has to be converted while it still runs.
`up --witness` refuses a directory that has data without a complete append-only file,
because Valkey would ignore the data and start empty. Do this on both servers before
`down`, and wait for `aof_rewrite_in_progress:0` and `aof_last_bgrewrite_status:ok`:

```sh
bin/valkeyduet cli config set appendonly yes
bin/valkeyduet cli info persistence
```

```sh
# server 1
bin/valkeyduet up --witness --role primary --peer 192.0.2.12 --announce 192.0.2.11 \
  --publish 192.0.2.11:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
# server 2
bin/valkeyduet up --witness --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
  --publish 192.0.2.12:6379:6379 --secret-file duet.secret --data /srv/valkeyduet
```

Both are read-only now. That is normal. While a node is attached to nothing Valkey
logs a failed connection about once a second, [12,685 to 12,900 bytes a minute](../test/results/witness-log-size.txt)
here. `valkeyduet` has no option for the size of the container log. Set a limit in
the runtime, for Docker with `log-opts` in `daemon.json`.

**4. The agents.** One per server, as the account that started the container.

```sh
# server 1. On server 2 use b.key and 192.0.2.12
bin/duetwitness node --witness 192.0.2.13:8010 --key-file a.key \
  --listen 192.0.2.11:8009 --experimental-automatic
```

**5. The first record.** Name the node whose data counts. Both agents must be
running.

```sh
bin/duetwitness init --witness 192.0.2.13:8010 --key-file operator.key --primary a
bin/duetwitness status --witness 192.0.2.13:8010 --key-file operator.key
```

The node becomes the primary after the waiting time of 10 s. The other one copies
from it, and `status` shows `PAIR(a)` and `HEALTHY`. Until then there is no failover.
Compare the number of keys in `status` with what you expect before you let the
applications in.

**6. The clients.** Point the load balancer at port 8009 of both agents. The paths
are those of [`valkeyduet serve`](routing.md), and the agent has some
[reasons of its own](#what-the-agent-answers). Do not run `serve` on these nodes: it
does not know the record, and its `/primary` answers 503 with `under_witness`.

**7. Rehearse.** Kill the primary, look at your clients, bring it back with
[`rejoin`](#bring-back-the-old-primary), and do the same in the other direction.

### Look first, without changes

Without `--experimental-automatic` the agent only observes. It changes neither the
node nor the record, and logs one line each time its next step would be different,
such as `would now: detach from the silent primary and ask for PROMOTE`. This also
works beside an ordinary pair that was started without `--witness`. In this mode
`/primary` is 503, so leave the load balancer on `valkeyduet serve`.

### As systemd user units

These units have not been run yet.

```ini
# ~/.config/systemd/user/duetwitness.service on the witness
[Service]
ExecStart=/usr/bin/python3 %h/valkeyduet/bin/duetwitness witness --keys %h/witness.keys --listen 192.0.2.13:8010
Restart=always
RestartSec=1

[Install]
WantedBy=default.target
```

On the servers use the `node` command of step 4 in the same way. Run
`loginctl enable-linger` for the account. An agent that stays down means no failover
and a failing `/primary`, so `Restart=always` matters there.

## Daily work

| Task | Command |
| --- | --- |
| See the record and both nodes | `duetwitness status` with the operator key or a node key. Exit 0 in `PAIR` when both agents report, both recorded server processes run in their roles and are open to clients, and no setting is in the way of a failover. Else 1. `--json` for machines |
| Move the primary | `duetwitness switch` with the operator key |
| Alert | `/health` of each agent, or `duetwitness status`. `SOLO` means that the next failure is an outage |
| Restart a replica | Restart its container. It becomes eligible again by itself, after it has copied everything |
| Restart the primary | `switch` first. A restart of the primary is a failover and needs a `rejoin` |

`valkeyduet switch`, `promote`, `promote --solo` and `rejoin` refuse on a node under
a witness, and `up` and `quadlet` refuse to drop `--witness`. The mark is the line
`WITNESS=1` in `duet.env` in the configuration directory, which is also mounted in
the container. An older copy of `valkeyduet` does not know the mark.

### Bring back the old primary

After a failover the old primary may hold plain writes that the new one never got.
It starts read-only, its agent closes it to clients, and it waits for a person.

```sh
podman start valkeyduet                             # if the container is down
bin/duetwitness rejoin --key-file a.key             # shows what only this node has
bin/duetwitness rejoin --key-file a.key --yes       # keeps a snapshot, then copies the new primary
```

This is [`valkeyduet rejoin`](recovery.md#bringing-back-the-old-primary) with one
more check: the record must name the other node. The step back to `PAIR` is
automatic. The agent of the primary closes the gate, waits until the replica has
everything and asks the witness. Check it with `duetwitness status`. The node stays
closed to clients until it has the copy. If the agent runs with `--state`, give `rejoin`
the same directory.

### When nobody may take over

If the only writer in `SOLO` dies, the other node has old data and stays read-only.
The same holds after both servers lost power, because both processes are new.
While the last primary is down, `status` only shows `node_unavailable` or `node_silent`
together with `not_paired`. Once Valkey runs on both servers again, it has the reason
`no_primary` and says that a person has to decide. First
try to bring the last primary back. Then decide which data counts:

```sh
bin/duetwitness force --witness 192.0.2.13:8010 --key-file operator.key --node a
```

This prints the record and both nodes and changes nothing. It shows how many keys each
node has. The offsets start again after a restart and do not compare. If both nodes
are up and open, `bin/valkeyduet verify` on one of them compares the copies key by key.
Otherwise look for the last changes in the log of the witness: a node that was the primary
in `SOLO` has the newer data.

After isolating the other node, repeat the command with
`--peer-fenced RECORD --accept-data-loss`. `RECORD` is your incident number: up to 128
letters, digits and the characters `. _ / -`, without spaces and with a letter or digit
first. Words such as `yes` or `RECORD` itself are refused. The witness writes it to its
log. It proves nothing by itself.

**The witness lost its record and one server is dead.** `force` needs a record. Give the
surviving node a new one, after isolating the other server:

```sh
bin/duetwitness init --witness 192.0.2.13:8010 --key-file operator.key --primary b \
  --peer-fenced RECORD --accept-data-loss
```

The new generation is about 1000 higher, because the dead server may have applied
records that nobody else knows. When it comes back it stays read-only. Then use `rejoin`.

**Two primaries.** `status` shows `two_primaries` when both nodes run as the primary. The
cause is a witness that was restored from an old copy, or two witnesses. The witness
freezes, and the agent whose record is not the one of the witness closes its node to
clients. The other node goes on. Both have writes of their own. Decide which node
counts and use `force`. `init` refuses here. The closed node reports `record_conflict` and
stays closed even when the wrong witness is gone and the right one answers again, because
somebody may have written on the other node in between. That needs `force` too.

### A node whose append-only file is damaged

After a power cut the file can end in the middle of a command. The node then does not
start, on purpose: `status` shows `Valkey does not answer`, and the container log says
`AOF verification failed`. The runtime starts it again and again until you run `down`.
If the other node is the primary, keep the files and start again as a replica:

```sh
bin/valkeyduet down
mv /srv/valkeyduet /srv/valkeyduet.damaged
bin/valkeyduet up --witness --role replica ...      # the other options as before
bin/duetwitness rejoin --key-file a.key --yes       # only if this node was the primary before
```

A node that was only a replica copies everything by itself. If the damaged node has the
only current data, do not do this. Repair a copy with `valkey-check-aof --fix` and
compare it with the other node first.

### Leave the witness

Stop both agents, then run `down` and `up` on the replica and after it on the
primary, with the same options but `--without-witness` in place of `--witness`. The
saved roles stay. Writes stop in between. Then stop the witness. If it serves other
pairs, move only the file `<cluster>.json` of this pair out of its state directory, take
the keys of this pair out of `witness.keys`, and start it again.

To come back later, move the state directory of the agent away on both servers and start
again at step 3. It is `~/.local/state/duetwitness/<cluster>-<node>`, such as `orders-a`,
unless you gave `node` another one with `--state`. The later commands then need no other
option. The state directory of the witness is `~/.local/state/duetwitness/witness`. There
`<cluster>.json` of this pair must be gone. Never give a witness that serves several
pairs a new state directory: all of them would lose their record.

## What happens when something fails

| What fails | Result |
| --- | --- |
| The primary, or its server | The replica takes over after about 15 s. Clients must connect again. |
| The replica, or its server | Writes are refused for about 3 s. Then the primary gets `SOLO` and goes on alone. |
| The replica returns | `PAIR` again without a person, after it has copied everything. Not if its [file is damaged](#a-node-whose-append-only-file-is-damaged). |
| The witness | Nothing for clients. There is no failover until it is back. `/health` is 503. |
| The link between the nodes | Both can ask the witness. The primary asks first, gets `SOLO` and goes on. The other node is refused. |
| The primary loses the witness only | It goes on, because the replica still confirms. |
| The primary loses replica and witness | Its gate closes. After 5 s its agent also closes it to clients. The replica takes over. |
| The witness together with either node, or with the link | Writes stop. Two failures are one too many. |
| The primary, while in `SOLO` | Outage until the primary returns and a person runs `force`. |
| The agent of the primary | Writes go on. `/primary` fails, so a load balancer sends no clients. The primary cannot go to `SOLO` when the replica dies. |
| The agent of the replica | No failover. |
| Both agents and nothing else | Direct writes go on. |
| The witness restarts | It reads its file and goes on. There is no waiting time. |
| The file of the witness is lost or damaged | It refuses every change. Service goes on. Run `init` with the present primary. It asks for `--accept-data-loss` if the other node has applied a newer record: that node may have been the primary since. If a server is dead as well, see [above](#when-nobody-may-take-over). |
| The disk of the witness is full | It grants nothing. A change counts only when it is on disk. |
| The witness was restored from an old copy | It freezes as soon as a node reports a newer record, or another record with the same generation. With one primary run `init`, with two run `force`. While only the stale node reaches it, it cannot notice, and there are two primaries until the links are back. Never restore it, and never run two. |
| The clock of a machine is wrong | The agents measure all waiting since boot. How long ago the replica heard from the primary comes from the clock of Valkey there, so a step on that machine can delay a failover. Valkey also uses the wall clock for its lag limit. If the clock is set back, the write gate of a cut-off primary stays open for that much longer. Its agent still closes the node to clients after about 5 s. Without a running agent both nodes can accept plain writes during that time. |
| A switch is interrupted | The mode stays `SWITCHING` and writes are refused. It ends by itself as soon as both nodes, their agents and the link between the nodes are up, also when one Valkey was restarted or the answer to the handover was lost. If a node or the link stays down, or both were restarted, use `force` with a node that is up. After a lost answer the old primary copies everything from the new one, and nobody accepts writes until the copy is done. Before that, the new primary can accept writes for a few seconds that `WAIT` does not confirm. They are lost if you then use `force` with the old primary. |

A demoted or closed node answers nobody except its own container, also while `rejoin`
copies. A replica that
waits for its promotion still answers reads with old data to clients that connect
directly.

## Writes that can still be lost

An `OK` to a plain `SET` is not a promise that the write survives a failover.
These can be lost:

1. A plain write that the replica had not received when the primary died.
2. A plain write between the cut of the link and the closing of the gate, up to
   about 7 s. In one test run with the primary cut off from both, 17 plain writes
   were lost and none of the 267 confirmed ones.
3. A plain write that an old primary accepts when its machine wakes up from a pause and
   the other node has taken over. It accepts what clients had queued until its agent has
   looked once. In 58 test runs with pauses of 30 and 120 s both nodes accepted writes
   for up to 0.19 s. If the pause leaves no trace in the clocks of the machine, as a
   resumed VM can do, it lasts about `--cut-after`: 4.5 to 6.2 s in 20 runs.
   If the agent does not run, only the lag limit of Valkey is left. A clock that is set
   back or a late acknowledgement then keeps the old primary open for longer, up to
   14.1 s in 20 runs with late acknowledgements.
4. Anything accepted in `SOLO`, if that machine is then lost. A crash there also
   loses what was not on disk yet, up to about a second.
5. A write confirmed by `WAIT`, if both machines lose power before it is on disk.
   `WAIT` confirms memory. `WAITAOF` covers the disk.
6. Whatever a person gives up with `force`, or loses by running two witnesses or an
   old copy of one.

From `PAIR`, a write for which `WAIT 1 <ms>` returned 1 survives the loss of any one
machine. A `WAIT` that returned 0, and a connection that broke before the answer,
mean unknown, not failed. Without a replica, in `SOLO`, `WAIT 1` returns 0 because
there is nobody to confirm.

`--max-lag-bytes N` on the agent stops a failover when the last position that the
primary reported is more than N bytes ahead, or not known. It limits the known gap,
not the real loss.

## Times

| Option of `node` | Default | |
| --- | --- | --- |
| `--solo-after` | 3 s | Must be shorter than `--failover-after`, so that a living primary asks first. |
| `--failover-after` | 5 s | The primary sends something every 2 s. |
| `--wait` | 10 s | Between detachment and promotion. Must be at least 3 s longer than `--max-lag` of the other server. With less, both nodes could accept plain writes for a moment, so the witness refuses `PAIR` and the agent does not fail over. |
| `--cut-after` | 5 s | When an isolated primary is closed to clients. Must be shorter than `--wait`. |

`/primary` is 200 only if the agent runs in automatic mode, the engine is the primary,
the applied record names this node and process, and the replica or the witness was
heard within 3 s. A primary in `SOLO` that cannot reach the witness therefore answers
503, although it still accepts direct writes. The load balancer has to notice a 503
within the 10 s of `--wait`.

### What the agent answers

`/primary`, `/replica` and `/health` give their reasons with a 503. Most are those of
[`serve`](routing.md#start-it). These are new or mean something else:

| Reason | Meaning |
| --- | --- |
| `not_elected` | The record names the other node, or an earlier process of this one. |
| `no_record` | The agent has not applied a record yet. Run `init`, or check the way to the witness. |
| `no_contact` | A primary has heard neither the replica nor the witness for 3 s. |
| `record_conflict` | The witness had another record with the same generation. See [two primaries](#when-nobody-may-take-over). |
| `observe_only` | The agent runs without `--experimental-automatic`. |
| `local_only` | The agent has closed the node to clients. With `serve` it is a node that was opened with `up --for-rejoin`. |
| `link_down` | The replica does not follow, or is detached on purpose. |
| `not_paired` | The record does not say `PAIR`, so there is no failover now. |
| `witness_unavailable` | No answer from the witness for 3 s. |
| `witness_no_record`, `witness_unreadable`, `witness_frozen` | The witness answers, but its record is missing, damaged or frozen. |
| `not_under_witness`, `diskless_load`, `no_lag_limit`, `wait_too_short` | A setting that rules out a failover. `duetwitness status` explains it. |

`duetwitness status` has some more: `node_silent` (no report for 5 s),
`node_unavailable` (Valkey there does not answer), `no_primary` (the recorded process does
not run as the primary), `replica_restarted` (the replica is not the recorded process),
`closed_to_clients` and `two_primaries`.

## Security

- Requests and replies carry an HMAC-SHA256 with a separate key per node and one for
  the operator. The two nodes cannot use each other's key, and cannot run operator
  commands. A recorded request cannot change anything later, because every request
  except the one of `status` needs the token from the last reply. Repeating it does not
  take that token from the real node. A recorded `status` request can be repeated until
  the key is changed, and shows the present record and both nodes.
- **Nothing is encrypted.** The messages contain roles, positions and key counts, no
  data. Use a private link or a tunnel, and let the firewall admit only the two servers
  and the machines on which people run `status`, `switch` and `force`. The witness limits
  the size, the time and the number of connections, but somebody who can reach the port
  can still use up those connections.
- **The port of each agent, 8009, has no login.** It shows roles and lag. Somebody who
  keeps its 64 connections busy makes `/primary` fail, and the load balancer then takes
  the node out of service. Admit only the load balancers.
- Protect a node key like the data. Whoever has one can cause a failover, can also
  cause loss, because the witness believes the primary's agent that the replica has
  everything, and can stop all failovers by freezing the witness with a false report.
  Whoever has the operator key can cause loss directly. To change a key, stop the witness and the agents, run `keygen` again and
  start them with the new files. The records stay.

## What was tested

- `make unit` checks a [model of the protocol](../test/witness_model.py) in every
  state within small bounds, with lost, late and repeated messages and with crashes
  that lose the end of the file. It also checks that a planned switch can end from
  every state. Leaving out any one rule makes the model find a lost write, two writers or
  a switch that cannot end. [Larger bounds](../test/results/witness-model.txt)
- `test/test_witness.py` covers the file and the network side of the witness.
  `test/test_witness_node.py` runs two real agents against the real record keeping
  and a pretended Valkey, through random faults.
- `test/witness.sh` runs two real Valkey nodes, the witness and both agents on one
  machine. In 12 kills of the primary none of 4712 confirmed writes was missing.
  Two planned switches under load left 740 and 773 ms without an accepted write.
  It also follows the procedures of this page for a damaged file, a lost record, a power
  loss of both servers, a server that is lost during a switch, and for leaving the witness
  and coming back.
  [The log of that run](../test/results/witness-arm64-docker.log)
- `test/witness-faults.py` freezes, cuts, kills, restarts and floods the parts, moves
  clocks and restores old files. In 463 runs none of 431188 confirmed writes was missing.
  [Results, with the runs in which both nodes accepted writes](../test/results/witness.md)
- All runs above were made with the present code. Only some
  [older excerpts and counter-tests](../test/results/README.md#witness) are from an
  earlier version, and are marked there.
- The conversion of an `rdb` pair in step 3 was done once by hand, with 5 keys.

Not tested:

- Three real machines. All processes shared one Docker host and one clock.
- Podman, x86_64, Quadlet and the systemd units above.
- HAProxy or keepalived in front of the agents.
- A real pause of a VM and a real power loss. The tests freeze containers, change the
  time that one process sees, and kill the witness between two steps of a write.
- Large data sets. Four fault runs had 100 MB. All others used fewer than 100,000 small
  keys.
- Python 3.6. The syntax was checked for 3.6, the tests ran on 3.9 and 3.12.
