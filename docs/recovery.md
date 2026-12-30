# Manual recovery of a two-node Valkey pair

[Two guest-loss drills with manual recovery](../test/results/manual-recovery.md) · [Expired approval and rejoin](../test/results/approval-expiry.md)

[한국어](recovery.ko.md) · [Monitoring](operations.md) · [Overview](../README.md)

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

## When to stop

- Confirmation needs both wall time and the system monotonic clock.
  Stop if either reading is unavailable, moves backwards or reaches
  five minutes since the plan. Check the host, then review a fresh plan.
  Never save the code and record ID in a retry script.

- If you cannot establish isolation, stop. A timeout, a DNS failure or a
  refused connection cannot prove the old writer is off. Block automatic
  restarts as well as client access.
- Preserve both data directories and recoverable backups before approving.
  If a disk is lost, preserve the surviving copy and decide how much
  missing data is acceptable.
- Review again after a state change or expiry. `--accept-data-loss` alone
  cannot promote. The promotion override `--force` has been removed.
  There is no third voter and no promotion on a timer. A node
  [under a witness](witness.md) refuses this procedure.

`--plan` leaves data and roles unchanged. A new plan supersedes the prior
one for that node. A user-private record under `~/.cache/valkeyduet/recovery`
contains a state fingerprint and a one-use code. The CLI consumes the code
before the operation, including attempts that subsequently fail. Restrict
the operator account. Do not pipe the preview into confirmation. This
workflow relies on independent fencing, access control and change review.

### When a replica is required

Keep `--require-replica` on both nodes if a lone primary should reject writes
after it detects the loss. There is still a detection window. In this policy,
keep `--solo` off. It explicitly relaxes the write requirement until restart
and needs its own `promote --plan --solo` followed by the same options on
confirmation. A primary that already requires a replica needs both steps too.

The candidate must be fully loaded, disconnected and following the exact
configured source. A different source address, an active failover or a
downstream replica stops the operation. Confirm the process and persisted
role after `REPLICAOF NO ONE` and `CONFIG REWRITE`. An unsuccessful command
can have already changed the in-memory role.

### Restarting an existing installation

New containers use `--restart no`. New Quadlets have `Restart=no` and no
boot target. Existing containers and units keep their previous settings.
During planned maintenance, capture a backup, check both roles and the
current mounts, then recreate the container or regenerate the unit with
the same data and configuration. Remove old autostart dependencies before
enabling the service. Check the effective runtime policy and user units.
Start the replica first, then the saved primary. Use the same `--announce`
on every configuration of this node. It must match the host and port
in the replica's `--peer`, even when both names resolve to the same address.
Check both copies, storage and replication history independently.

The new entrypoint checks the saved role on every start, including a
manual runtime restart. It requires an authenticated, disconnected replica
of this primary that is neither loading nor synchronizing. A missing AOF
manifest, a volatile primary or an RDB without a matching replication ID
and offset stops a normal restart. A new primary is a bootstrap operation.
Never initialize both sides as primary, or create a new primary over a
replacement disk. Preserve both copies if startup fails.

### Protecting the only good copy

Before any restart, isolate writes and preserve both volumes and private
configuration directories. For a saved AOF primary, the entrypoint runs
`valkey-check-aof` on the manifest and refuses to truncate an incomplete
tail. Budget time for a full scan with `--start-timeout`. A clean report
does not detect a valid but old backup or a lost acknowledged write. A
full synchronization from an older primary could roll the replica back.
If uncertain, keep both isolated and examine independent copies and the
client ledger. Do not repair the only copy in place.

Remove the previous container with `down` or stop its unit before
`up` or `quadlet`. These commands check the runtime before rewriting
settings, including when an old container is stopped. Use a dedicated
owner-only configuration directory (0700) and private saved passwords
(0600). Keep persistence, replication and port settings out of
`--extra-config`. Review startup logs privately as they may include
configuration lines with credentials. An unmarked data directory that
already contains a snapshot or AOF cannot initialize a new primary.

## Restarting the only remaining node

A saved primary does not start unless its replica answers, because the other
node may have been promoted and may hold newer writes. If the other server is
gone, a reboot or an image update therefore leaves the remaining primary down.
Its log says `Peer unavailable`. This also applies after `promote`.

There are two ways to start it.

- Start a new replica first, on another machine with an empty volume, at the
  address in this node's `--peer`. Then start this node as usual.
- Start this node alone. Isolate the other server first and make sure that it
  cannot restart. Then repeat the original command with three more options.
  `RECORD` is your incident or change ID.

```sh
bin/valkeyduet down
bin/valkeyduet up --role primary --announce server-1 --peer server-2 \
  --secret-file duet.secret --data /srv/valkeyduet \
  --alone --peer-fenced RECORD --accept-data-loss
```

`--alone` skips only the question to the peer. A missing or damaged append-only
file or snapshot is still refused, and so is `--persistence none`. If the peer
answers in any role, refuses the login or has a name that does not resolve, the
node does not start.

The permission is for one start. The command is refused while the container
exists, and a failed command leaves no permission behind. After the next stop
the node refuses again until the peer is back or you repeat the command. A
primary that was started with `--require-replica` still refuses writes. Use
`promote --plan --solo` for that.

The tool cannot tell which writes only the other node has. If its data turns
up later, open it with `--for-rejoin` as described below and compare. An empty
machine joins with `up --role replica`. For Quadlet, stop the unit and use `up`
until the second node is back.

## Bringing back the old primary

Keep applications fenced. Stop its systemd unit first if one exists.
Use the original name, volume, network, addresses, persistence, write policy
and secret. The example uses the default name, AOF and a host directory.
It assumes server 1 used to be primary. `down` removes the stopped container
while retaining data.

```sh
bin/valkeyduet down
bin/valkeyduet up --for-rejoin --role primary --announce server-1 \
  --peer server-2 --secret-file duet.secret --data /srv/valkeyduet
bin/valkeyduet rejoin
```

This mode publishes no ports and binds Valkey to container loopback.
Administrators with container access can still write. Inspect both histories,
back them up and reconcile the differences. Only when you have chosen the
peer's copy should you confirm on server 1.

```sh
bin/valkeyduet rejoin --yes
bin/valkeyduet verify --wait 60
```

From before the snapshot until the node follows the peer, `rejoin` holds
writes on it. A client that still reaches the node waits and then gets
`READONLY`, so no write is acknowledged and then lost. If the data changed
while the command ran, it prints a warning. Keys that expired count too. If no
key has an expiry, find that client: it was writing to the copy you gave up. If
a write still gets in after the snapshot, `rejoin` stops and the node stays a
primary.

Validate the saved RDB separately. The recovery container stays local even
after a successful rejoin. `check` reports `local_only` when replication
has caught up. Recreate the normal replica before resuming service.

```sh
bin/valkeyduet down
bin/valkeyduet up --role replica --announce server-1 --peer server-2 \
  --secret-file duet.secret --data /srv/valkeyduet
```

For Quadlet, regenerate the normal unit after `down` and start it manually
instead of using the final `up` command. Use a single supervisor throughout.

## Before restoring traffic

A [load balancer that asks `serve`](routing.md) moves clients after a
promote. It does not isolate the old primary. Do that first.

1. After any loss of contact or failed command, inspect the actual running
   roles on both hosts before retrying.
2. Run `bin/valkeyduet check --json` and `bin/valkeyduet verify --wait 60` on both
   nodes. Check application-specific data and preserve divergent histories.
3. Both copies can agree after losing the same write. Check an independent
   ledger or [reconcile client acknowledgements](https://github.com/fjvbn2003/duet-lab/blob/main/docs/reconciliation.md).
   Verify a separate backup restore and meet your loss and recovery-time
   objectives before reopening traffic.

Replication lag and data volume affect both loss and recovery time.
Validate these limits against your own workload and failure modes.
