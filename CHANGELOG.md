# Changelog

All notable changes to valkeyduet are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the version
numbers follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the version is 0.x, any release may change commands, options or output.

## [Unreleased]

- New option `up --role primary --alone --peer-fenced RECORD --accept-data-loss`
  starts the only remaining primary once while its peer cannot be reached.
  Before, no command could restart it after the other server was lost, not
  even after an approved `promote`. All checks of the saved data stay, and a
  peer that answers is refused. Run `down` first: the option is refused while
  the container exists. See [restarting the only remaining
  node](docs/recovery.md#restarting-the-only-remaining-node). New scenario `t18`.

- New option `up --role primary --restore FILE` loads an RDB backup into the empty
  data directory of a new primary. The snapshot that `rejoin` keeps works too.
  Before, no command could load a backup. A `dump.rdb` put in place by hand was
  ignored with the append-only file, and `up` reported 0 keys with exit 0. A
  damaged file, a newer RDB version, a directory with other files and a peer that
  answers are refused. The reported number of keys is read from the running server.
  See [both copies are lost](docs/recovery.md#both-copies-are-lost). New scenario
  `t19`.

- When Docker cannot start a helper container, the message now shows the reason
  instead of the line `Run 'docker run --help' for more information`.

- Read the system monotonic clock in whole seconds for operator confirmation
  on Python 3.6, where `clock_gettime_ns` is unavailable. Refuse promotion
  if either clock cannot be read. The five-minute window and one-use
  confirmation rules are unchanged.

- Check `SENTINEL CKQUORUM` before, during and after a monitor outage
  without granting the observers authority to promote a replica.

- Contrast the native planned handoff, `switch`, emergency plan refusal
  and the two-writer risk of a direct detach in `make compare`. Correct
  the distinction between Sentinel detection quorum and authorization.

- Reject an unknown scenario before starting any containers. Count an
  incomplete run or an empty scenario as a test failure. Return 77 when
  all requested scenarios are explicitly skipped.

### Optional third machine (experimental)

- New command `bin/duetwitness`: automatic failover with a small third machine.
  Its `witness` keeps one durable record per pair. A `node` agent beside each
  Valkey node promotes the replica only after the witness has recorded it. The
  agent only observes unless it is started with `--experimental-automatic`.
  See [the guide](docs/witness.md), also for the writes that can still be lost.
  It has only been run with all parts on one machine.
- `up` and `quadlet` take `--witness`. The node then starts read-only and attached
  to nothing, whatever its saved role, and leaves the role to the agent. The option
  implies `--require-replica`, sets `--max-lag` to 5 unless given, needs `--announce`
  and the append-only file, and lets the container come back after a failure.
  `--without-witness` goes back to manual control. A directory with data and without a
  complete append-only file is refused, because Valkey would start empty over it.
- `switch`, `promote` and `rejoin` refuse on a node that was started with
  `--witness`. `serve` answers 503 on `/primary` there, with the new reason
  `under_witness`.
- The agent of a primary does not use wall clocks to judge whether it is still in contact
  with its replica. `duetwitness status` shows key counts, two
  primaries, closed nodes and settings that prevent a failover. `init` and `force` can
  also be used when one server is lost and the witness lost its record or is frozen.
- `test/witness-faults.py` tries to break that failover with frozen nodes, cut and
  one-way links, moved clocks, killed agents, power cuts of the witness and replayed
  requests. In 463 runs on one Docker host no write confirmed by `WAIT` was missing.
  Both nodes accepted plain writes at the same time for up to 0.9 s after a pause or a
  busy primary, up to 6.2 s after a pause that the machine could not notice, up to 14.1 s
  with a dead agent and late acknowledgements, and after the witness was restored from an
  old copy, until the links were back. See the [results](test/results/witness.md).
- Nothing changes for nodes that were started without `--witness`, except that `up` stops
  waiting as soon as Podman reports the container as `stopped`.

### Upgrading

- Replace `bin/valkeyduet` on both hosts. No container, unit, configuration
  file or secret changes, and nothing has to be recreated.
- `check` and `status` now report a pair as degraded when a save failed or the
  primary does not accept writes. Expect an alert where that was hidden. New
  `reasons` in JSON and `duet_fault`: `persistence_error`, `memory_limit`.
  `writes_blocked` now covers every cause, not only `--require-replica`.
  JSON schema 1 is unchanged. `status --json` has the new field `write_error`
  and more fields under `this` and `peer`. The human output has new lines only
  when something is wrong.

### Port defaults

- **Breaking**. New host port mappings default to loopback. Set `--publish`
  explicitly for a two-host deployment. Existing containers and units
  keep their previous bindings. [Check your installation](docs/operations.md#port-settings).

### Verification

- Compare stream groups, pending deliveries and individual hash field
  expiry. Validate server identity and the number of distinct keys
  scanned in every database. The default hash check requires Valkey 9.
- Add `verify --summary` for counts without key names and `--min-keys`
  to reject an unexpectedly empty comparison. See [results](test/results/verify-scope.md).

### Breaking changes

- Require a five-minute, single-use `promote --plan` confirmation, a
  separate `--peer-fenced` record and explicit acceptance of possible
  write loss. Remove the promotion override `--force`. See the
  [recovery guide](docs/recovery.md) before upgrading.
- Disable container and Quadlet restarts by default. New units do not
  start at boot. Regenerate older units during a maintenance window.
- Verify role, source address, Valkey process and replication position on
  the recovery connection. Require confirmation before relaxing the replica
  requirement on an existing primary.
- Refuse a saved primary restart unless the expected replica confirms
  the source. Set `--announce` on both hosts. Start the replica first.
  Require a matching replication position and checksum for RDB restarts.
  A volatile primary stays down. Check the AOF and its segments before
  reopening a saved primary, and reject truncated logs.
- Refuse to reuse unmarked primary storage or reconfigure an existing
  container. Require a private configuration directory. Keep runtime
  startup logs and one-time confirmation codes out of demo output.
- Use `up --for-rejoin` to inspect a former primary on container loopback.
  Recreate the normal replica before resuming service.
- Restrict cleanup of systemd tests to the units owned by the current run.

### Operations

- Record [two manual recovery drills](test/results/manual-recovery.md)
  on separate hosts, with a process kill, VM halt and rejoin on the original disk.

- Isolate test containers, volumes, networks and files by run. `make clean`
  lists runs. Use `make clean RUN=<run-id>` to remove one inactive run.
- Use a temporary image tag for the offline restore drill. Preserve existing tags.

- Stop by full ID even between automatic restarts. Recheck shutdown before removal.

- Record a rolling reboot on two guests, with checks and two-sided reads before and after every write.
- Add English and Korean contributor instructions, branch guidelines and issue templates.

### Added

- `serve`: read-only HTTP role checks on `/primary`, `/replica`, `/health` and
  `/state`, so that HAProxy, keepalived or another load balancer follows a
  `switch` or a manual `promote`. See [routing](docs/routing.md). Routing is not
  fencing.
- The HAProxy, keepalived and systemd examples of the routing guide are files in
  `examples/routing/`. `test/routing.sh` runs them with replaced addresses,
  ports, paths and container name, and CI does so on Ubuntu 24.04. `make routing`
  starts it. A unit test fails if the guide and the files
  differ. The guide has the measured times.
- Read-only `check` with JSON schema 1, Prometheus gauges and per-probe timeouts.
  See the [operations guide](docs/operations.md) and [two-guest trial](test/results/operations.md).
- Check roles, replication history and lag without writing a canary.
  Set a byte ceiling with `--max-lag-bytes`.
- A per-user operation lock prevents overlapping local changes to the same target.

### Fixed

- `serve` answered 503 on `/primary` for a whole `--interval` after one lost
  probe of a healthy primary, 2 s by default. That can be two failed checks in
  a row in the HAProxy example, which closes every session. A lost probe is now
  repeated once, at once. A node that is down still turns 503 with the first
  lost probe.
- `serve` refuses a `--stale-after` below twice `--interval`, or less than 1 s
  above it. Just above `--interval`, a healthy node turned `local_stale` in every
  interval.
- `rejoin --yes` lost writes that the old primary acknowledged after its
  safety snapshot, and still reported success. Writes on the node are now held
  from before the snapshot until it follows the peer. Clients that still reach
  it wait and then get `READONLY`. `rejoin` warns when the node was still being
  written to, and stops if a write got in after the snapshot. A pause that was
  already set stays if `rejoin` stops.
- `status` and `check` said HEALTHY while the primary refused every write
  after a failed save (`MISCONF`) or at `maxmemory` (`OOM`). `status` also
  claimed that a write had reached the peer.
- When both nodes are primaries, `status` now says to isolate the node you
  give up before running `rejoin`.
- Refuse an incomplete replica or an active failover during a planned switch.
  Report an unknown outcome when confirmation is lost. Attempt to persist
  both role changes even if one connection fails.
- Recheck before promotion and before replacing local data. Require a new,
  validated RDB for rejoin. A preview leaves a disconnected replica untouched.
- Publish complete Quadlet files atomically. Check container identity before
  shutdown. `down` now fails when the runtime cannot confirm a stop.

## [0.1.0] - not tagged yet

The first version. The tag `v0.1.0` is made on the day the repository is made
public, and this heading then gets that date.

### Added

- `up`: starts one node's Valkey container as primary or replica with the
  settings a pair needs (append-only file, no delay before a full copy, a
  10 s replication timeout, a 64mb backlog, an ACL account for the peer). The
  data directory remembers the node's role; a directory without its role file
  is refused, so a wiped primary cannot empty its replica.
- `quadlet`: writes the same container as a Podman Quadlet unit for systemd.
- `status`: roles and the Valkey version of both nodes, the replication link,
  how many bytes the replica is behind, and a canary timed until the replica
  has it. Exit 0 healthy, 1 degraded. `--json` for machines.
- `switch`: planned exchange of roles with Valkey's `FAILOVER`, from either
  node. Both nodes store the new role.
- `promote --accept-data-loss [--solo]`: makes the replica the primary when
  the primary is gone. Without the option it explains what can be lost and
  changes nothing.
- `rejoin [--yes]`: turns a returned old primary into a replica of the peer,
  after showing what only it has and keeping a snapshot of it.
- `verify`: compares every key with the peer's by type, content and expiry.
- `--require-replica`: the primary refuses writes while no replica follows it.
- `--persistence aof|rdb|none`, `--backlog-size`, `--repl-timeout`,
  `--announce`, `--extra-config`.
- `bundle` and `load`: the Valkey image as a tar file with a checksum file,
  for a server that cannot pull it. `load` refuses a file that does not match
  its checksum and warns when the image is for another processor type.
- `version` and `--version`: the tool, Python, the runtime, and for a node's
  container the image, its id, platform and digests, and the server
  version.
- `cli`, `down`, `secret`.
- Rootless Podman and Docker. Without `--runtime` or `VALKEYDUET_RUNTIME` the
  tool uses Podman, or Docker on a host that has no Podman.
- Passwords are kept in files of a private config directory and never put on
  a command line.
- Tests: `test/scenarios.sh` (twelve scenarios), `test/hostdir.sh` (data in a
  host directory), `test/walkthrough.sh` (the operator's sequence of
  `examples/README.md`), `test/offline.sh` (the image removed and loaded from
  a `bundle` file). Every run prints the tool version, the host, the runtime,
  the image id and digest, and the server version at its top.
- `Makefile` (`make lint`, `make test`, `make clean`), a CI workflow, and a
  plan for a test on two separate hosts (`docs/two-host-test.md`).

### Tested with

The logs are in [`test/results/`](test/results/README.md); what the numbers in
them mean is in [`docs/scenarios.md`](docs/scenarios.md).

| Started (UTC) | Host, runtime | Valkey | Script | Result |
|---|---|---|---|---|
| 2026-12-10T18:38:04Z | x86_64, Rocky Linux 9.8, rootless Podman 5.8.2, SELinux enforcing | 9.2.2, image id `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `scenarios.sh` | 92 ok, 0 failed, 873 s |
| 2026-12-10T18:53:13Z | the same | the same | `scenarios.sh`, second run | 92 ok, 0 failed, 869 s |
| 2026-12-10T19:08:09Z | the same | the same | `hostdir.sh` | 9 ok, 0 failed |
| 2026-12-10T19:08:32Z | the same | the same | `walkthrough.sh` | completed |
| 2026-12-10T19:09:16Z | the same | the same | `offline.sh` | 7 ok, 0 failed |
| 2026-12-10T18:40:21Z | arm64, macOS 26.5.2, Docker Desktop with engine 29.7.2 | 9.2.2, image id `sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91` | `scenarios.sh` | 87 ok, 0 failed, 764 s; the systemd half of t11 skipped |
| 2026-12-10T18:53:07Z | the same | the same | `hostdir.sh` | 9 ok, 0 failed |
| 2026-12-10T18:53:30Z | the same | the same | `walkthrough.sh` | completed |
| 2026-12-10T18:54:15Z | the same | the same | `offline.sh` | 7 ok, 0 failed |
| 2026-12-10T19:37:39Z | CI, GitHub-hosted runner `ubuntu-24.04` (x86_64, Ubuntu 24.04.5 LTS), Docker engine 28.0.4 | 9.2.2, image id `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `scenarios.sh` | 87 ok, 0 failed, 806 s; the systemd half of t11 skipped |
| 2026-12-10T19:51:07Z | the same | the same | `hostdir.sh` | 9 ok, 0 failed |
| 2026-12-10T19:37:38Z | CI, a runner of the same image, rootless Podman 4.9.3 | 9.2.2, image id `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `scenarios.sh` | 92 ok, 0 failed, 800 s |
| 2026-12-10T19:51:04Z | the same | the same | `hostdir.sh` | 9 ok, 0 failed |

On both hosts the pull of `docker.io/valkey/valkey:9.2` resolved to the index
digest `sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91`.
The CI logs list the same digest. The lint job of the CI run checked the test
scripts with ShellCheck at level `warning` and reported nothing.

In every run the two nodes were containers on one machine.

### Known limitations

- No automatic failover and no fencing: when the primary dies, writes stop
  until a person runs `promote`, and a returned old primary still acts as a
  primary until `rejoin` is run there.
- Replication is asynchronous: a write acknowledged by a primary that dies
  may not have reached the replica. Measured losses are in the
  [README](README.md#how-safe-is-an-acknowledged-write).
- `rejoin` discards what only the old primary had; a snapshot is kept and
  nothing merges it back.
- The link between the nodes is not encrypted.
- Clients are not redirected to the new primary.
- The complete list is under "Known limitations" in the
  [README](README.md#known-limitations).

### Not measured

- Two separate hosts with a real network between them.
- A reboot or power loss of a host.
- Valkey versions other than 9.2.2, and Redis.
- Podman on macOS, Quadlet on arm64, and Docker on Linux outside CI.
- A `bundle` file made by one runtime and loaded by the other.
- TLS, which valkeyduet does not configure.
- Data sets larger than 200001 keys, values larger than 8 MiB, and clock
  differences between the nodes.
