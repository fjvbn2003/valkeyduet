# Testing on two real hosts (prepared, not run)

**Not measured.** Every result in this repository comes from a rig that runs
both nodes as containers on one machine
([docs/scenarios.md](scenarios.md)). This page says what a run on two separate
hosts needs and which steps it would take. It has never been executed: no
second host with a container runtime was available when it was written. Treat
it as a plan, not as a result. There is no script for it yet; the steps below
are the tool's own commands, typed by hand.

## What a two-host run would show that the rig cannot

- **Replication through the published port.** In the rig the two nodes talk
  over a container network and the published port is not on the path. On two
  hosts every replicated byte goes through the port forwarding of the runtime
  (for rootless Podman a user-space proxy) and the host firewall.
- **The address a node is known by.** After a `switch` the old primary follows
  the address under which it knew its replica. In the rig that is the
  replica's own address on the shared network. Behind port forwarding the
  primary may see another address, which is what `--announce` is for. `switch`
  checks the address before it changes anything; whether that check and
  `--announce` do their job between two hosts is not measured.
- **Real latency** in the `status` canary, in the switch times, and above all
  in the "acknowledged writes lost when the primary is killed" counts. On one
  machine the replica is a fraction of a millisecond away and nothing was lost
  while the link was healthy (t03). With a real network that window is wider.
- **A link that drops packets silently.** In the rig a cut removes both nodes
  from the link network. Behind a firewall rule, or with a pulled cable, a
  connection just stops answering. That is the case `repl-timeout 10` and
  `min-replicas-max-lag 10` are there for.

Still not covered by this plan: a host reboot or power loss (the plan stops or
kills the container, not the machine), clock differences between the hosts,
packet loss or added delay, Quadlet units on both hosts, and TLS.

## What it needs

| | |
|---|---|
| Two Linux hosts | Python 3.6 or later, and Podman or Docker for a user who may run containers. For rootless Podman: `loginctl enable-linger USER`, or the containers stop when the last session of that user ends. |
| The Valkey image on both | The same image on both hosts. Pull it on each (`podman pull docker.io/valkey/valkey:9.2`), or pull once and carry it over with `valkeyduet bundle` and `valkeyduet load` ([examples](../examples/README.md#0-before-you-start-on-both-servers)). With Podman an image carried over this way shows no registry digest; compare the image id (`valkeyduet version` prints both). |
| One TCP port between the hosts, both directions | The published Valkey port, 6379 unless `--publish` says otherwise. Each host must be able to open a connection to that port on the other. |
| A way to cut the link | For example nftables rules on one host that drop everything from and to the other host's address (`sudo nft`). Run the commands from a console or a third machine: a cut made over an SSH session that crosses the same link cuts that session too. |
| Room | The image is listed with 132 MB by `podman images` on the x86_64 test host ([notes](../test/results/0.1.0-x86_64-podman-notes.txt)). With 200001 small keys the runtime reported 75.67MB and 62.89MB of memory for the two containers there (t01); memory on two real hosts is not measured. |

### Is the port open?

Before starting, check the port in both directions. With nothing listening yet
a closed port and a filtered port look different, which is already useful:

```sh
# on server 2, towards server 1 (192.0.2.11); then the same the other way round
timeout 3 bash -c '</dev/tcp/192.0.2.11/6379' && echo open || echo "closed or filtered"
```

"Connection refused" at once means the packets arrive and nothing listens yet:
good. A wait of 3 s means something drops them. The usual places:

- **The host firewall.** With firewalld, allow the port from the peer only:
  `sudo firewall-cmd --permanent --add-rich-rule='rule family=ipv4 source address=192.0.2.12 port port=6379 protocol=tcp accept' && sudo firewall-cmd --reload`
  (not run in this project).
- **A network policy around virtual machines.** If the two hosts are virtual
  machines on a Kubernetes cluster (KubeVirt, for one), a NetworkPolicy that
  lists the ports allowed between them must list this one.
- **The published address.** `--publish 127.0.0.1:6379:6379` is reachable from
  the same host only. Publish on the address of the link:
  `--publish 192.0.2.11:6379:6379`.

## The steps

Addresses as in [examples/README.md](../examples/README.md): server 1 is
`192.0.2.11`, server 2 is `192.0.2.12`. Keep the output of every command; that
output is the result.

1. **Versions.** On both: `valkeyduet version`, `uname -srm`, the runtime's
   `info`. The image id must be the same on both.
2. **Start.** On server 1 `up --role primary --peer 192.0.2.12 --announce 192.0.2.11`,
   on server 2 `up --role replica --peer 192.0.2.11 --announce 192.0.2.12`,
   each with `--secret-file` and `--publish ADDRESS:6379:6379`. Then `status`
   on both (expect HEALTHY and a canary time that contains the network) and
   `verify`.
3. **Switch, both ways.** `switch` on server 1, `status` on both, `switch` on
   server 2. Expect "partial resync" both times. If `switch` refuses with
   "that address does not lead to the replica", the `--announce` values are
   wrong: that refusal is itself a result worth keeping.
4. **Switch under load.** Run a writing client against the primary (any client
   that records which writes were acknowledged; `test/probe.py load` does this
   but talks to the rig's containers by name and would need changing), switch,
   and count acknowledged writes missing on the new primary. Expected: none.
5. **Kill the primary under load.** `podman kill` the primary's container
   while the client writes, then count the acknowledged writes the replica
   does not have. This is the number the rig cannot give. Repeat it several
   times, with and without `WAIT 1 100` after each write.
6. **Promote and rejoin.** `promote --accept-data-loss` on the replica; start
   the old primary; `status` (expect "BOTH NODES ARE PRIMARY"); `rejoin` and
   `rejoin --yes` on the old primary; `verify`.
7. **Cut the link for 15 s and for 75 s** while writing a little on the
   primary. Record how long the replica needs after the link returns and
   whether it was a partial or a full resync. With `--require-replica`, record
   when the primary starts to refuse writes.
8. **Reboot a host** (not in the rig at all): with Quadlet units and
   lingering enabled, reboot the replica's host, then the primary's host, and
   record what `status` says after each.

## What to record

For every run: the date, both hosts' kernel and distribution, the runtime and
its version, whether it is rootless, the image id on both hosts, the network
between them (same switch, routed, a tunnel) and its round-trip time
(`ping -c 20`), and the complete output. Results belong in `test/results/`
with a line in its `README.md`, like the one-host runs.
