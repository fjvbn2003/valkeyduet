# Two servers, step by step

The whole life of a pair, in the order an operator meets it: bring the image,
make the secret, start the primary, join the replica, check, exchange the
roles for maintenance, and what to do when the primary dies and when it comes
back.

The servers in this example:

| | Address | Starts as |
|---|---|---|
| server 1 | `192.0.2.11` | primary |
| server 2 | `192.0.2.12` | replica |

Both have rootless Podman and a user called `admin`. With Docker the commands
are the same; add `--runtime docker` or set `VALKEYDUET_RUNTIME=docker`.

**Where the answers come from.** Every block marked "answer" is copied from
[`test/results/0.1.0-x86_64-podman-walkthrough.log`](../test/results/0.1.0-x86_64-podman-walkthrough.log),
the output of [`test/walkthrough.sh`](../test/walkthrough.sh), which runs this
sequence for real. It runs it on the test rig: two containers named `vd-a` and
`vd-b` on one machine, with `10.94.0.11` and `10.94.0.12` as their addresses
on the rig's stand-in for the wire. So the answers show those addresses where
you will see yours, and the times in them contain no real network. The
sequence has not been run on two separate servers
([docs/two-host-test.md](../docs/two-host-test.md)).

## 0. Before you start (on both servers)

```sh
python3 --version                              # 3.6 or later
podman --version
loginctl enable-linger "$USER"                 # rootless Podman: without it the container stops when you log out
```

Copy the tool to both servers. It is one file:

```sh
scp bin/valkeyduet admin@192.0.2.11:
scp bin/valkeyduet admin@192.0.2.12:
```

The Valkey image has to be on both servers. Where the servers can reach a
registry, `podman pull docker.io/valkey/valkey:9.2` on each is enough. Where
they cannot, make a file on a machine that has the image and carry it over:

```sh
# on a machine that has the image (same processor type as the servers)
./valkeyduet bundle
scp valkeyduet-image.tar valkeyduet-image.tar.sha256 admin@192.0.2.11:
scp valkeyduet-image.tar valkeyduet-image.tar.sha256 admin@192.0.2.12:

# on each server
./valkeyduet load valkeyduet-image.tar
```

Answer of `bundle`:

```text
saved docker.io/valkey/valkey:9.2 to valkeyduet-image.tar
image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
platform   linux/amd64
digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
file       131787264 bytes, sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a
checksum   valkeyduet-image.tar.sha256
Copy both files and bin/valkeyduet to the other host, then run there: valkeyduet load valkeyduet-image.tar
```

Answer of `load`:

```text
checksum   ok (sha256 cfe068e47d861d52bb7a5fe5cf254f2ff06c77cd4b9e69f56d7a15907f12438a)
Loaded image: docker.io/valkey/valkey:9.2
image      docker.io/valkey/valkey:9.2
image id   sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa
platform   linux/amd64
digest     docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91
digest     docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
digest     docker.io/valkey/valkey@sha256:b47b071e96e2790da9f446a346cc61f8d8e743d24a43e55bf77186cf847e915f
```

`load` compares the file with `valkeyduet-image.tar.sha256` before it hands it
to the runtime, and refuses a file that was cut short on the way. In this
answer the image was already on the machine, so the first two digest lines
still show what it was pulled by. The third, `sha256:b47b071e…`, is one that
Podman listed after this image had been loaded from a file earlier. On a host
that got the image from the file alone, that was the only digest Podman
listed, and no registry knows it. The image id is what to compare
([measured](../test/results/README.md) with `test/offline.sh`).

TCP port 6379 must be open from each server to the other. Nothing else crosses
the link. [docs/two-host-test.md](../docs/two-host-test.md#is-the-port-open)
shows how to check it.

## 1. One secret for both servers

```sh
# on server 1
(umask 077; set -C; ./valkeyduet secret > duet.secret)
scp -p duet.secret admin@192.0.2.12:
```

The secret is the password of the account the two nodes use to talk to each
other. Whoever has it can read every key
([SECURITY.md](../SECURITY.md)).

## 2. The first server, as the primary

```sh
# on server 1
./valkeyduet up --role primary --peer 192.0.2.12 --announce 192.0.2.11 \
    --secret-file duet.secret --publish 192.0.2.11:6379:6379
```

Answer:

```text
node up as primary in 797 ms (new data directory, 0 keys)
```

`--announce` is the address at which the other server reaches this one, and
`--publish` binds the port to that address instead of loopback. The data goes into a named volume called `valkeyduet-data`. To keep it
in a directory of your choice, add `--data /srv/valkeyduet` (an absolute path;
the directory must exist and belong to you).

Until the second server is up, `status` says so and exits with
1:

```text
this node                          primary, Valkey 9.2.2, 0 keys
peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.12:6379: No route to host)   <--
replication link                   no replica connected   <--
writes without a replica           accepted
DEGRADED
```

## 3. The second server, as the replica

```sh
# on server 2
./valkeyduet up --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
    --secret-file duet.secret --publish 192.0.2.12:6379:6379
```

Answer:

```text
node up as replica of 10.94.0.11:6379 in 1616 ms (0 keys)
```

Now both sides should say HEALTHY. On server 1:

```text
this node                          primary, Valkey 9.2.2, 0 keys
peer                               replica of 10.94.0.11:6379, Valkey 9.2.2, 0 keys
replication link                   up, last data from the primary 1 s ago
replica is behind by               0 bytes (primary at offset 170)
a write here reaches the peer      0.3 ms
writes without a replica           accepted
HEALTHY
```

On server 2:

```text
this node                          replica of 10.94.0.11:6379, Valkey 9.2.2, 0 keys
peer                               primary, Valkey 9.2.2, 0 keys
replication link                   up, last data from the primary 0 s ago
replica is behind by               0 bytes (primary at offset 289)
this node has the primary's writes yes (checked in 0.7 ms)
writes without a replica           accepted
HEALTHY
```

`verify` compares every key:

```text
IDENTICAL: 0 keys
```

And `version` says what is running. Keep this output with any problem report:

```text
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

## 4. Writes go to the primary

```sh
./valkeyduet cli set greeting hello      # on server 1
./valkeyduet cli get greeting            # on server 2
./valkeyduet cli set greeting changed    # on server 2
```

Answers, in that order:

```text
OK
```

```text
hello
```

```text
READONLY You can't write against a read only replica.
```

The replica refuses writes. Applications must write to the primary, and must
know both addresses, because the primary can change.

## 5. Planned maintenance: exchange the roles first

Server 1 needs a reboot. Make server 2 the primary before, with nothing lost:

```sh
./valkeyduet switch        # on either server
```

Answer:

```text
switched in 898 ms: the peer is now the primary (it was 0 bytes behind when the switch began)
the old primary follows it again after 898 ms (partial resync)
```

Server 1 is now the replica:

```text
this node                          replica of 10.94.0.12:6379, Valkey 9.2.2, 1 keys
peer                               primary, Valkey 9.2.2, 1 keys
replication link                   up, last data from the primary 1 s ago
replica is behind by               0 bytes (primary at offset 355)
this node has the primary's writes yes (checked in 1.0 ms)
writes without a replica           accepted
HEALTHY
```

A write on server 1 is refused from now on, and server 2 takes it:

```text
READONLY You can't write against a read only replica.
```

```text
OK
```

Both nodes wrote their new role to their data directory. After server 1's
container was restarted (the maintenance), it was still the replica:

```text
this node                          replica of 10.94.0.12:6379, Valkey 9.2.2, 1 keys
peer                               primary, Valkey 9.2.2, 1 keys
replication link                   up, last data from the primary 0 s ago
replica is behind by               0 bytes (primary at offset 609)
this node has the primary's writes yes (checked in 0.9 ms)
writes without a replica           accepted
HEALTHY
```

There is no need to switch back. The pair works the same either way round.

## 6. The primary dies

Server 2, now the primary, loses power. (In the run the container was killed.)
On server 1, `status` exits with 1:

```text
this node                          replica of 10.94.0.12:6379, Valkey 9.2.2, 1 keys
peer                               UNREACHABLE (Could not connect to Valkey at 10.94.0.12:6379: Connection timed out)   <--
replication link                   DOWN for 2 s   <--
DEGRADED
```

Server 1 stays a replica. Wait for recovery of server 2 if the application
cannot tolerate missing writes.

### Operator-confirmed promotion

A disconnected replica stays in that role. Pause application writes. Use
independent power or management controls to prevent the old writer from
serving clients or restarting. Record its identity and the evidence. The
record ID documents your decision. This tool cannot enforce an external fence.

Run the following on the replica. **Stop after the first command.** Review
the candidate (run id, replication history and offset), backups and client acknowledgements.
If the loss is unacceptable, leave writes paused.

```sh
./valkeyduet promote --plan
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
  ./valkeyduet promote --confirm "$CODE" --peer-fenced "$RECORD" --accept-data-loss
)
```

Follow the [recovery and upgrade procedure](../docs/recovery.md) to rejoin
the old node. Compare both copies and reconcile client acknowledgements
before routing writes.

## 7. The old primary comes back

Keep server 2 fenced from clients. A normal restart of its old primary
is now refused. Back up both volumes and preserve the original settings.
Open the old copy only on its container's loopback interface. Use the
same network, data and secret settings as on first setup.

```sh
# Server 2
./valkeyduet down
./valkeyduet up --role primary --for-rejoin --peer 192.0.2.11 \
    --announce 192.0.2.12 --secret-file duet.secret
./valkeyduet status
```

The status on server 2 shows both saved primary roles. The following
transcript illustrates a pair with divergent data.

```text
this node                          primary, Valkey 9.2.2, 1 keys
peer                               primary, Valkey 9.2.2, 2 keys
roles                              BOTH NODES ARE PRIMARY. Nothing is replicated. Choose the node whose data you give up, isolate it from applications and run `valkeyduet rejoin` there   <--
writes without a replica           accepted
DEGRADED
```

The administrator deliberately created `order:2` through a local connection
in the drill. Keep application traffic blocked. Review what only this
copy holds before replacing it.

```sh
./valkeyduet rejoin        # on server 2
```

```text
this node: primary, Valkey 9.2.2, 2 keys
the peer:  primary, Valkey 9.2.2, 2 keys
The two histories cannot be lined up by position (this node loaded its data from disk after a restart).
Compared key by key: 1 keys exist only on this node, 0 keys differ, 1 keys exist only on the peer.
  only here     order:2
Becoming a replica replaces everything on this node with the peer's data.
Nothing changed. Run again with --yes to keep a snapshot of this node and rejoin.
```

That is the list of what will be discarded. If something in it matters, copy
it out now (`./valkeyduet cli get ...`). Then:

```sh
./valkeyduet rejoin --yes
```

```text
this node: primary, Valkey 9.2.2, 2 keys
the peer:  primary, Valkey 9.2.2, 2 keys
The two histories cannot be lined up by position (this node loaded its data from disk after a restart).
Compared key by key: 1 keys exist only on this node, 0 keys differ, 1 keys exist only on the peer.
  only here     order:2
Becoming a replica replaces everything on this node with the peer's data.
snapshot of this node kept at /data/valkeyduet-backup/before-rejoin-20261210T190908Z.rdb (164 bytes) in its data directory
REJOINED: this node follows 10.94.0.11:6379 (full resync, 2 keys, link up after 694 ms)
```

Server 2 now follows server 1. It still accepts only local connections.
Validate the snapshot first, then restore normal access.

```sh
./valkeyduet verify --wait 60
./valkeyduet down
./valkeyduet up --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
    --secret-file duet.secret --publish 192.0.2.12:6379:6379
./valkeyduet check --json
./valkeyduet status
```

The expected role is replica.

```text
this node                          replica of 10.94.0.11:6379, Valkey 9.2.2, 2 keys
peer                               primary, Valkey 9.2.2, 2 keys
replication link                   up, last data from the primary 1 s ago
replica is behind by               0 bytes (primary at offset 714)
this node has the primary's writes yes (checked in 0.9 ms)
writes without a replica           accepted
HEALTHY
```

```text
IDENTICAL: 2 keys
```

The key that only server 2 had is gone from the pair (`exists` answers 0):

```text
0
```

It is still in the snapshot that `rejoin` kept in the data directory. The
snapshot is an ordinary Valkey RDB file; nothing merges it back for you, and
nothing deletes it:

```text
before-rejoin-20261210T190908Z.rdb
```

## 8. A server loses its data

Server 2's disk was replaced. Start it as a replica again and it copies
everything from server 1:

```sh
# on server 2
./valkeyduet down
podman volume rm valkeyduet-data          # in real life the volume is already gone
./valkeyduet up --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
    --secret-file duet.secret --publish 192.0.2.12:6379:6379
```

```text
node up as replica of 10.94.0.11:6379 in 1581 ms (2 keys)
```

```text
IDENTICAL: 2 keys
```

If it is the **primary** that lost its data, do not start it as a primary: an
empty primary empties its replica. valkeyduet refuses to start a node whose
data directory has no role file
([scenario t07](../docs/scenarios.md#t07-persistence-traps)). Promote the
replica (step 6), then start the emptied server with `--role replica`.

## 9. Taking the pair down

```sh
./valkeyduet down          # on each server
```

```text
removed container vd-a; the data and the config directory are kept
```

The data volume and the config directory (`~/.config/valkeyduet/valkeyduet`)
stay. `up` with the same options brings the node back in the role it had.

## Manual start with systemd (rootless Podman)

`quadlet` writes the same container as a systemd unit:

```sh
./valkeyduet quadlet --role replica --peer 192.0.2.11 --announce 192.0.2.12 \
    --secret-file duet.secret --publish 192.0.2.12:6379:6379
systemctl --user daemon-reload
systemctl --user start valkeyduet
loginctl enable-linger "$USER"
```

Scenario t11 starts such a unit on the x86_64 test host and runs `switch` and
`verify` against it. Lingering keeps systemd available after logout.
The generated unit does not start at boot. Inspect both nodes before you
start it, and retire older boot dependencies during maintenance.
