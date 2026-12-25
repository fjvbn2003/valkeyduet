# Test results

[Two-guest trial](operations.md) · [Machine-readable evidence](two-guest.json)

The saved output of the runs that the documentation quotes. A number in
`README.md`, `docs/`, `examples/` or `CHANGELOG.md` should be findable in one
of these files. The logs are the output as it was printed; none was edited,
except that the line `Test run <run ID>` was removed from the two witness logs
named below.
The five `0.1.0-ci-ubuntu-…` files were cut out of the logs of one GitHub
Actions run: the time the runner puts before every line and the runner's own
lines around each step were removed, nothing else.
The notes files collect what the commands that started the runs printed,
under headings that were added afterwards.

## How to read a header

Since 0.1.0 every run prints, before its results:

```text
valkeyduet scenarios: podman version 5.8.2, image docker.io/valkey/valkey:9.2, 2026-12-10T18:38:04Z
# tool: valkeyduet 0.1.0, python 3.9.25, bash 5.1.8(1)-release
# host: Linux 5.14.0-687.10.1.el9_8.0.1.x86_64 x86_64, Rocky Linux 9.8 (Blue Onyx), 2 CPUs, 3833069568 B memory
# runtime: podman version 5.8.2, rootless true, crun, network netavark, storage overlay
# other containers running on this runtime when the run started: 0
two nodes started in 5381 ms
# image: docker.io/valkey/valkey:9.2, id sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa, linux/amd64, digest docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91 docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb
# server: A Valkey 9.2.2, B Valkey 9.2.2, build e1fde3e9bfd988f7, as the container sees its system: Linux 5.14.0-687.10.1.el9_8.0.1.x86_64 x86_64
```

- `tool`: the valkeyduet version under test, and the Python and bash that ran it.
- `host`: kernel and architecture (`uname -srm`), the operating system, CPUs
  and memory of the machine the test was started on. No host name.
- `runtime`: the container runtime. For Docker Desktop also the Linux VM the
  engine runs in, which has its own kernel, CPU count and memory.
- `other containers`: how many containers that do not belong to the test were
  running on the same runtime when the run started. What they did during the
  run was not recorded, and the times in the logs include whatever that cost.
  The x86_64 host is a virtual machine; other load on its physical host is
  not visible from inside it.
- `image`: the tag, the id of the image on that host, its platform, and the
  digests the runtime lists for it. Printed after the nodes are up.
- `server`: `valkey_version` from `INFO` on both nodes, the build id, and the
  system as the container sees it.

(The example is the header of `0.1.0-x86_64-podman-scenarios.log`.)

## 0.1.0

The runs valkeyduet 0.1.0 is released with.

| File | Script | Started (UTC) | Host, runtime | Result |
|---|---|---|---|---|
| [`0.1.0-x86_64-podman-scenarios.log`](0.1.0-x86_64-podman-scenarios.log) | `test/scenarios.sh` | 2026-12-10T18:38:04Z | x86_64 VM, Rocky Linux 9.8, rootless Podman 5.8.2 | 92 ok, 0 failed; 873 s |
| [`0.1.0-x86_64-podman-scenarios-run2.log`](0.1.0-x86_64-podman-scenarios-run2.log) | `test/scenarios.sh`, second run | 2026-12-10T18:53:13Z | the same | 92 ok, 0 failed; 869 s |
| [`0.1.0-x86_64-podman-hostdir.log`](0.1.0-x86_64-podman-hostdir.log) | `test/hostdir.sh` | 2026-12-10T19:08:09Z | the same | 9 ok, 0 failed |
| [`0.1.0-x86_64-podman-walkthrough.log`](0.1.0-x86_64-podman-walkthrough.log) | `test/walkthrough.sh` | 2026-12-10T19:08:32Z | the same | completed |
| [`0.1.0-x86_64-podman-offline.log`](0.1.0-x86_64-podman-offline.log) | `test/offline.sh` | 2026-12-10T19:09:16Z | the same | 7 ok, 0 failed |
| [`0.1.0-x86_64-podman-notes.txt`](0.1.0-x86_64-podman-notes.txt) | what the commands that started the three jobs printed: the state of the host before, each script's exit status and wall time, the image listing before and after `offline.sh` | | | |
| [`0.1.0-arm64-docker-scenarios.log`](0.1.0-arm64-docker-scenarios.log) | `test/scenarios.sh` | 2026-12-10T18:40:21Z | arm64, macOS 26.5.2, Docker Desktop (engine 29.7.2) | 87 ok, 0 failed, the systemd half of t11 skipped; 764 s |
| [`0.1.0-arm64-docker-hostdir.log`](0.1.0-arm64-docker-hostdir.log) | `test/hostdir.sh` | 2026-12-10T18:53:07Z | the same | 9 ok, 0 failed |
| [`0.1.0-arm64-docker-walkthrough.log`](0.1.0-arm64-docker-walkthrough.log) | `test/walkthrough.sh` | 2026-12-10T18:53:30Z | the same | completed |
| [`0.1.0-arm64-docker-offline.log`](0.1.0-arm64-docker-offline.log) | `test/offline.sh` | 2026-12-10T18:54:15Z | the same | 7 ok, 0 failed |
| [`0.1.0-arm64-docker-notes.txt`](0.1.0-arm64-docker-notes.txt) | each script's exit status and wall time, the registry's listing of the tag, and the output of the pull | | | |
| [`0.1.0-ci-ubuntu-docker-scenarios.log`](0.1.0-ci-ubuntu-docker-scenarios.log) | `test/scenarios.sh` | 2026-12-10T19:37:39Z | CI, GitHub-hosted runner `ubuntu-24.04` (x86_64, Ubuntu 24.04.5 LTS), Docker engine 28.0.4 | 87 ok, 0 failed, the systemd half of t11 skipped; 806 s |
| [`0.1.0-ci-ubuntu-docker-hostdir.log`](0.1.0-ci-ubuntu-docker-hostdir.log) | `test/hostdir.sh` | 2026-12-10T19:51:07Z | the same | 9 ok, 0 failed |
| [`0.1.0-ci-ubuntu-podman-scenarios.log`](0.1.0-ci-ubuntu-podman-scenarios.log) | `test/scenarios.sh` | 2026-12-10T19:37:38Z | CI, a runner of the same image, rootless Podman 4.9.3 | 92 ok, 0 failed; 800 s |
| [`0.1.0-ci-ubuntu-podman-hostdir.log`](0.1.0-ci-ubuntu-podman-hostdir.log) | `test/hostdir.sh` | 2026-12-10T19:51:04Z | the same | 9 ok, 0 failed |
| [`0.1.0-ci-ubuntu-notes.txt`](0.1.0-ci-ubuntu-notes.txt) | from the same GitHub Actions run: the runner image and its version for each of the three jobs, the output of the lint job (`make lint STRICT=1`, which runs ShellCheck), and the versions the two scenario jobs print first | | | |

The last line of each log (`# exit N, wall time N s`) was added by the command
that started the run; everything else is the script's own output. The CI logs
have no such line.

Valkey in all of them: server 9.2.2, image `docker.io/valkey/valkey:9.2`.

| Host | Image id | Digests the runtime listed at the start of the scenarios run |
|---|---|---|
| x86_64, Podman | `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91 docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb` |
| arm64, Docker | `sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91` | `valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91` |
| CI runner, Docker | `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91` |
| CI runner, Podman | `sha256:80a99d0da7e6849533d851751302285eac5204ba06c24db3a3763e01eb4336aa` | `docker.io/valkey/valkey@sha256:1789cb9924bde095461d6d1f4543deefa5929aaff7808a86f4b8f0f275a60b91 docker.io/valkey/valkey@sha256:818fea220fdbaccee35349beeaa36d8def5b6183a43cac431c34b9386e14caeb` |

`sha256:1789cb99…` is the digest of the image index that the tag resolved to
on both hosts. `sha256:818fea22…` is the linux/amd64 manifest in that index
(the registry's listing is in `0.1.0-arm64-docker-notes.txt`). On the arm64
host Docker Desktop shows the index digest as the image id; Podman shows a
different id for the linux/amd64 image. The x86_64 logs made after t12 first ran
list a third digest, `sha256:b47b071e…`: Podman listed it once the image had
been loaded from a `bundle` file. In `0.1.0-x86_64-podman-offline.log`, where
the image is removed first, it is the only digest after the load. The image
id is the same before and after.

## Routing, refused writes, and a rejoin under load

| File | Script | Started (UTC) | Host, runtime | Result |
|---|---|---|---|---|
| [`routing-arm64-docker.log`](routing-arm64-docker.log) | `test/scenarios.sh t15 t16 t17` | 2026-12-25T01:24:54Z | arm64, macOS 26.5.2, Docker Desktop (engine 29.7.2) | 26 ok, 0 failed; 122 s |
| [`lost-probe-arm64-docker.log`](lost-probe-arm64-docker.log) | `test/scenarios.sh t15`, with a lost probe | 2026-12-25T14:05:04Z | the same | 14 ok, 0 failed; 84 s |
| [`lost-probe-before-arm64-docker.log`](lost-probe-before-arm64-docker.log) | the same test against the tool before lost probes were repeated | 2026-12-25T14:03:44Z | the same | 13 ok, 1 failed: the lost probe; 76 s |
| [`routing-ci-ubuntu-haproxy-docker.log`](routing-ci-ubuntu-haproxy-docker.log) | `test/routing.sh haproxy` | 2026-12-25T13:50:00Z | CI runner, Docker 28.0.4, HAProxy 2.8.30 | 35 ok, 0 failed; 114 s |
| [`routing-ci-ubuntu-haproxy-podman.log`](routing-ci-ubuntu-haproxy-podman.log) | `test/routing.sh haproxy` | 2026-12-25T13:48:53Z | CI runner, Podman 4.9.3, HAProxy 2.8.30 | 35 ok, 0 failed; 125 s |
| [`routing-ci-ubuntu-keepalived.log`](routing-ci-ubuntu-keepalived.log) | `test/routing.sh keepalived` | 2026-12-25T13:51:56Z | CI runner, keepalived 2.2.8 | 14 ok, 0 failed; 97 s |
| [`routing-ci-ubuntu-systemd.log`](routing-ci-ubuntu-systemd.log) | `test/routing.sh systemd` | 2026-12-25T13:53:37Z | CI runner, Docker 28.0.4, systemd 255 | 10 ok, 0 failed; 15 s |

Unreleased version, after 0.1.0. No HAProxy, keepalived or systemd was involved
in the first three runs. The CI logs are from
[run 51794110672](https://github.com/fjvbn2003/valkeyduet/actions/runs/51794110672) of
commit c93cf21, Ubuntu 24.04 on x86_64, without the runner's timestamps.

## Witness

| File | Script | Started (UTC) | Host, runtime | Result |
|---|---|---|---|---|
| [`witness-arm64-docker.log`](witness-arm64-docker.log) | `RUNS=12 test/witness.sh` | 2026-12-25T18:21:47Z | arm64, macOS 26.5.2, Docker Desktop (engine 29.7.2) | 132 ok, 0 failed |
| [`witness.md`](witness.md) | `test/witness-faults.py`, faults F1 to F16 except F15, and planned switches | 2026-12-25 | the same | 463 runs, 0 failed, no confirmed write missing. The page also counts the lost plain writes |
| [`witness-faults.log`](witness-faults.log) | the output of those runs, one line each | 2026-12-25 | the same | 463 runs, 0 failed |
| [`witness-faults-f10.txt`](witness-faults-f10.txt) | how long both nodes accepted writes in each run of F10 | 2026-12-25 | the same | taken from the result file of the script |
| [`witness-faults-broken.log`](witness-faults-broken.log) | the same script with one rule taken out of `bin/duetwitness`. At the end the earlier version in the two newest tests | 2026-12-25 | the same | **earlier version**, see below and `witness.md` |
| [`witness-faults-detail.txt`](witness-faults-detail.txt) | excerpts of agent logs and of `INFO` | 2026-12-25 | the same | **earlier version**, headings added |
| [`witness-log-size.txt`](witness-log-size.txt) | how fast the container log of a detached node grows | 2026-12-25T18:48Z | the same | 12,685 to 12,900 bytes a minute |
| [`witness-model.txt`](witness-model.txt) | `test/witness_model.py` with several bounds, then without each rule | 2026-12-25 | arm64, macOS 26.5.2, Python 3.9.6 | no violation, 12 of 12 mutants found |
| [`witness-scenarios-arm64-docker.log`](witness-scenarios-arm64-docker.log) | `test/scenarios.sh`, for the commands without a witness | 2026-12-25T18:34:33Z | arm64, macOS 26.5.2, Docker Desktop (engine 29.7.2) | 140 ok, 0 failed; 1303 s |

Unreleased version, after 0.1.0. SHA-256 of the tested files:
`a44c0e34df13c4cb82358f599d21b3c798068e9ffce03cb9cb7d0b650eebe1b9` for `bin/duetwitness` and
`95019bab84e58cc722ff8c1ffeb882c4d91ca51e29f0c603eb7e067f78f2d542` for `bin/valkeyduet`.
The two files marked **earlier version** were made with
`b6ae40c08caaed692153b22c87f400af9d77e422c48462f847cadda23bb3f68b` for `bin/duetwitness`, before
the last fixes, and were not repeated.
In `witness.sh` the nodes ran as containers limited to 256 MB, the witness and both agents
as processes on the same machine. Other containers ran at the same time. The protocol model
ran beside `witness.sh`, and fault runs beside `scenarios.sh`. The line `Test run` with the run ID was removed from the
logs of `witness.sh` and `scenarios.sh`. After these runs only the client of `witness.sh`
and the check of w02 that uses it were changed: they now compare the node of the last accepted write, and
the log prints it.

## Earlier runs

Made on the arm64 host while 0.1.0 was being written, before the test printed
the header described above and before scenario t12 and the version checks
existed. They are kept because [docs/scenarios.md](../../docs/scenarios.md)
refers to them.

| File | What it is | Started (UTC) | Result | Edits |
|---|---|---|---|---|
| [`dev-arm64-docker-t03-t05-t06.log`](dev-arm64-docker-t03-t05-t06.log) | t03, t05 and t06 while the rig still cut the link on one side only; the run was stopped in t06 | 2026-12-10T17:42:17Z | 2 checks failed: the cut did not cut | none |
| [`dev-arm64-docker-t05-t06.log`](dev-arm64-docker-t05-t06.log) | t05 and t06 after the rig took both nodes off the link network | 2026-12-10T17:50:18Z | 14 ok, 0 failed | none |
| [`dev-arm64-docker-t07-t11.log`](dev-arm64-docker-t07-t11.log) | t07 to t11 while t10 still tried `DEBUG` with the peer account | 2026-12-10T17:55:46Z | 29 ok, 1 failed | none |
| [`dev-arm64-docker-run1.log`](dev-arm64-docker-run1.log) | `scenarios.sh`, t01 to t11, first complete pass | 2026-12-10T17:58:49Z | 80 ok, 0 failed; 740 s | none |
| [`dev-arm64-docker-run2.log`](dev-arm64-docker-run2.log) | the same again | 2026-12-10T18:11:38Z | 80 ok, 0 failed; 739 s | none |
| [`dev-arm64-docker-extra-config.log`](dev-arm64-docker-extra-config.log) | supplementary check by hand: `--extra-config` with an ACL user | 2026-12-10T18:25:19Z | | none |

No file contains a host name, a user name or a host address. `10.94.0.x` is
the rig's own container network. `.work/` in a path is the rig's work
directory inside the repository.
