# Contributing to valkeyduet

[한국어](CONTRIBUTING.ko.md) · [Branches and releases](BRANCHING.md) · [Security](SECURITY.md)

A useful first contribution can be a failing test, clearer example,
translation or a brief account of a restore drill. Cover a replica loading or reconnecting during a health check.

## Start with a small reproduction

1. Check the [issues](https://github.com/fjvbn2003/valkeyduet/issues) for related work.
   Include the command, versions, expected behavior and the smallest
   synthetic fixture that demonstrates the problem.
2. Fork the project and create a short-lived branch from current `main`.
3. Run the offline checks below, add a failing regression and run them again
   after the fix. Exercise the changed behavior on a disposable host.
4. Open a focused pull request against `main`. Describe the risk to existing
   data, test output, compatibility and how an operator can roll back.
   Drafts are welcome for early feedback.

### Offline

```sh
make lint unit
```

### Small live test

Use a clean test account and a separate host. Integration scripts can
create and remove containers, networks, volumes or local fixtures with
reserved names. Keep production credentials and data off this host.

```sh
test/scenarios.sh t01
```

## Safety and review

Keep exactly two service endpoints. A third host may observe a test.
A failed probe must never promote, replace, redirect or delete a writer.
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
  ```

  They start two Valkey containers on the local machine, named `vd-a` and
  `vd-b`, with three `vd-` networks, and remove only those. `make clean`
  removes what an interrupted run left behind. The scenarios took 13 to 15
  minutes on the two hosts they were measured on
  ([test/results](test/results/README.md)).
- `test/offline.sh` is different: it removes the Valkey image from the machine
  and loads it back from a file made by `valkeyduet bundle`. Run it when you
  change `bundle` or `load`, on a machine where losing the image for a moment
  is acceptable.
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
