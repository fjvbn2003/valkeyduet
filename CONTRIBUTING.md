# Contributing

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
