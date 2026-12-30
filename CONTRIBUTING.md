# Contributing to valkeyduet

[한국어](CONTRIBUTING.ko.md) · [Branches and releases](BRANCHING.md) · [Security](SECURITY.md)

A diagnostic ends with `Connection refused`. It starts with `AUTH failed`.
Does that tell us the peer is down?

## When a line arrives in pieces

Run these [session tests](test/test_session.py) from the repository root
on Linux or macOS with Python 3.9+. They feed bytes to `os.read` without
connecting to Valkey.

```sh
python3 -B test/test_session.py -v -k complete_diagnostic -k authentication_errors
```

The first test tries every two-part split of a timeout message.
Even a split inside `timed` must leave the diagnostic intact.

The second appends `Connection refused` to an authentication error.
The result must retain `AUTH failed` and drop the sensitive server text.
`require_missing_peer` stops the operation because this reply cannot
establish that the other node is down.

Use a short synthetic message for a new case. Identify which decision in
[manual recovery](docs/recovery.md) it should stop.

## Start with a small reproduction

1. Check the [issues](https://github.com/fjvbn2003/valkeyduet/issues) for related work.
   Include the command, versions, expected behavior and the smallest
   synthetic fixture that demonstrates the problem.
2. Fork the project and create a short-lived branch from current `main`.
3. Run the offline checks below. For a bug, reproduce it in a test first,
   then run the checks again after the fix. Exercise the changed behavior on a disposable host.
4. Open a focused pull request against `main`. Describe the risk to existing
   data, test output, compatibility and how an operator can roll back.
   Drafts are welcome for early feedback.

### Offline

```sh
make lint unit
```

To check just the first example with Python 3.9+, run `python3 -B test/test_replay.py`.
It runs both [English](README.md) and [Korean](README.ko.md) commands,
compares their output and checks that an incomplete record stops the replay.
If you collect a new [two-host trial](test/results/two-guest.json), review
each read and the probe result before updating the example. Preserve any
unexpected outcome in the test notes. Remove host details and secrets.

### Small live test

Use a disposable account and host with Python 3.9+, Make and a local
container engine. Keep production data and credentials off the host.
Run one suite at a time because the ports and subnets are shared, or give each
its own `VALKEYDUET_TEST_NET`, `VALKEYDUET_TEST_PORT_A` and `VALKEYDUET_TEST_PORT_B`.

```sh
test/scenarios.sh t01
```

### Cleaning up after a test

Each local run prints a random ID. It uses the ID for container and network
names, volumes and a private directory under `.work/`. Set `VALKEYDUET_TEST_DIR`
to choose a different parent. Use a checkout and a test path without spaces
or shell metacharacters. The test root may contain unrelated files.

The exit handler removes the test resources by default. `KEEP=1` retains
the scratch directory and any resources the scenario left running.
An interrupted run can contain credentials. Never upload its directory.
After the shell exits, use the same account, runtime context and test root.

```sh
make clean                 # list test IDs without deleting anything
make clean RUN="$run_id"   # set run_id to the exact ID you inspected
```

Cleanup checks the owner record, directory identity and original process.
It refuses an active run or a changed directory. If an old run predates
the IDs, inspect its resources manually. Review any test systemd units
left after an abrupt stop before cleaning up.

## Safety and review

Keep exactly two service endpoints. A third host may observe a test.
In `bin/valkeyduet` a failed probe must never promote, replace, redirect or
delete a writer. Automatic changes belong in `bin/duetwitness`, and only after
the witness has recorded them. A change to its protocol needs the same change in
`test/witness_model.py`, and a run of `test/witness-faults.py`.
Show both refused and successful operations when changing recovery behavior.
Cover a retry after interruption and preserve both originals on uncertainty.
Redact identifiers, secrets, local paths and private network details from
public output. Use [private reporting](SECURITY.md) for vulnerabilities.

## Project-specific notes

Bug reports with a reproducing scenario are the most useful contribution.
Include the output of `valkeyduet version` from both nodes.

- The CLI is one Python file, standard library only (Python 3.6+), and it
  reaches Valkey only through `valkey-cli` inside the container. Keep it that
  way: the target is a server where nothing can be installed.
- Every behaviour claimed in the README has a check in `test/scenarios.sh`.
  A change in behaviour comes with a change to a scenario.
- Run the checks before sending a pull request:

  ```sh
  make lint                                        # syntax; shellcheck if it is installed
  make unit                 # offline checks and guard regressions, no containers
  make test                                        # all scenarios
  VALKEYDUET_RUNTIME=docker make test T=t02        # Docker, one scenario
  test/hostdir.sh                                  # data in a host directory
  test/routing.sh                                  # HAProxy, keepalived and systemd examples
  make witness                                     # after a change to bin/duetwitness
  ```

  They start two Valkey containers and three local networks.
  `t15` also starts `valkeyduet serve` on free loopback ports, at most two at a time.
  `test/routing.sh` skips the parts whose programs are missing and then ends
  with status 77. Its keepalived part uses `sudo` for two network namespaces.
  The scenarios took 13 to 15 minutes on the two hosts in
  [the original test results](test/results/README.md).
- `test/offline.sh` removes a temporary tag, loads the tag from the
  archive and starts a pair from it. The source image stays cached.
  A cold-host install still needs a separate, empty test machine.
- A run prints the versions it measured at its top. When a result goes into
  the documentation, the log goes into `test/results/` with a line in its
  `README.md`. Logs must not contain a host name, a user name, a host address
  or a secret.
- The scenarios must run with bash 3.2 and BSD tools (macOS) as well as on
  Linux: no `date +%N`, `timeout`, `sed -i`, `sha256sum` or associative arrays.
  Anything that needs a clock goes into `test/probe.py`.
- Commands for Valkey are sent on standard input with every argument quoted by
  `quote()`. Passwords travel in files and in the environment of `valkey-cli`
  inside the container, never on a command line.
- The tool changes the peer in exactly one place, `switch`. A new command that
  needs to change the other node needs a very good reason.
- Numbers in the documentation are measured, and say where. Do not add a
  number that was not measured; write "not measured" instead.
- User-visible changes get a line in `CHANGELOG.md` under "Unreleased".
