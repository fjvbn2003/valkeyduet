# Security policy

Only the latest release is supported. valkeyduet is experimental (0.x); fixes go
into a new release rather than being backported.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately
through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability**. Include the output of `valkeyduet version` (the
tool, the runtime, the image and the Valkey version) and the steps to
reproduce.

## What valkeyduet sets up

- **Two credentials per node**, both in the config directory
  (`~/.config/valkeyduet/NAME`, mode 0700, every file 0600), mounted read-only
  into the container:
  - `admin.pw`: a random password for Valkey's `default` user, generated on
    the first start and different on each node. valkeyduet uses it for this
    node only.
  - `secret`: the shared secret you supply with `--secret-file`. It is the
    password of the ACL user `valkeyduet` on both nodes, the account the other
    node logs in with.
- **What the shared secret can do.** The ACL rule is
  `%R~* -@all +@read +eval_ro +select +info +ping +echo +psync +replconf
  +failover +config|rewrite`. In words: read every key, receive the
  replication stream, and run the two commands `switch` needs (`FAILOVER`, and
  `CONFIG REWRITE` so that the new role survives a restart). It cannot write a
  key, read or change settings, list or create users, flush, run a script that
  writes, or run `REPLICAOF` or `SHUTDOWN` (checked in scenario t10). Treat the secret like a
  backup of the data. Note that `FAILOVER` has a `FORCE` form that hands over
  without waiting for the replica; whoever holds the secret can trigger that
  and lose recent writes.
- **Passwords are never put on a command line.** `valkey-cli` receives them
  through its environment inside the container, read from the mounted files by
  a small script; the server receives its settings on standard input. Scenario
  t10 samples the host's and the containers' process lists while `status`,
  `verify` and `switch` run and looks for the three passwords.
- **Data files are private.** Valkey runs with umask 077, so the snapshot, the
  append-only file and the snapshots kept by `rejoin` are readable by the
  Valkey user only.

## What it does not protect

- **The link is not encrypted.** valkeyduet does not configure TLS. The
  replication stream and the peer account's login cross the link in the clear.
  Put the two nodes on a private link, or a tunnel such as WireGuard. TLS
  between the nodes is not implemented and not measured.
- **Port 6379.** New mappings default to loopback.
  [Publish only on a private link](docs/operations.md#port-settings)
  (`--publish 192.0.2.1:6379:6379` binds it to the address on the link between
  the two servers) and allow it from the peer and your applications only.
- **`serve` has no login and no TLS.** Anyone who reaches its port can read
  the roles, the lag and the reasons. It never shows keys, addresses, IDs or
  secrets, and it accepts no command. The default address is loopback. For a
  balancer on another host use a private address and a firewall rule
  ([routing.md](docs/routing.md)). Someone who holds all 64 connections open
  can make the balancer believe that the node is down.
- **The witness and its agents** (`duetwitness`, optional) sign their messages and
  do not encrypt them. Whoever holds a node key can cause or stop a failover and, with
  false reports, a loss of writes. Whoever holds the operator key can cause a loss
  directly. The role port of the agent has no login, like that of `serve`. See
  [docs/witness.md](docs/witness.md#security).
- **The role file contains the running settings after a role change.**
  `switch`, `promote` and `rejoin` make Valkey write its role with
  `CONFIG REWRITE`, and Valkey writes every setting along with it:
  `/data/valkeyduet.conf` then holds the shared secret in the clear
  (`primaryauth`) and a SHA-256 hash of the admin password. The file is mode
  0600 inside the data directory and is cut back to the role line at the next
  start. Protect the data directory like the config directory.
- **The peer is trusted completely.** A replica applies whatever its primary
  sends. A compromised primary is a compromised pair, as with any replication.
- **Application accounts** are yours to manage. ACL users are not replicated:
  define them in a file and pass it with `--extra-config` on both nodes.
- **The image file made by `bundle`.** `load` compares the file with the
  `.sha256` file next to it. That catches a file damaged or cut short on the
  way. It does not prove where the file came from: whoever can replace the
  tar can replace the checksum file too. Carry both over a channel you trust,
  and compare the image id that `valkeyduet version` prints with the one on
  the machine that made the file.
- **Data at rest** is not encrypted by valkeyduet. The snapshots `rejoin`
  keeps in `/data/valkeyduet-backup` hold all the data the node had; remove
  them when you no longer need them.
