# A write across a broken link

[Evidence in JSON](two-guest.json) · [Operations guide](../../docs/operations.md) · [한국어 운영 가이드](../../docs/operations.ko.md)

On 2026-12-14 UTC we wrote `v1` on A, waited for B to see it,
interrupted traffic between the guests and wrote `v2` on A. We read
a Valkey key from both nodes at every step. Once traffic resumed, the
last value reached B without a promotion or a repair.

| Link | Read on A | Read on B | Check exit | Report |
| --- | --- | --- | --- | --- |
| Connected | `v1` | `v1` | 0 | Healthy |
| Partitioned | `v2` | `v1` | 1 | `peer_unavailable` |
| Reconnected | `v2` | `v2` | 0 | Healthy |

A remained the primary. B served a local replica read throughout the cut. The trial made no role changes.

## How we checked

- Two x86-64 KubeVirt guests on separate workers, each with 4 vCPUs and
  5 GiB provisioned memory, Rocky Linux 9.8, SELinux enforcing and
  rootless Podman 5.8.2. Both used `docker.io/valkey/valkey:9.2`. The
  recording includes the container image ID and SHA-256 of the code.
- A temporary rule inside guest B dropped traffic to and from A.
  An independent management path stayed available. The observer ran
  `valkeyduet check --json --timeout 3` on site A with the pair settings.
  It waited for each row of the table above, then ran `verify --wait 60`.
- Prometheus 3.5.0 `promtool check metrics` accepted both the direct
  `check --prometheus` output and the textfile from `duet-lab collect`.

After verification, `down` succeeded twice on each guest. We checked
that the container was gone and the named data volume still existed.

This is a functional trial with one writer. Timing includes polling and
command startup. It cannot establish a loss bound, a latency target or a
guarantee of convergence after conflicting writes.

## Try the same sequence locally

From [Duet Lab](https://github.com/fjvbn2003/duet-lab), run the following
with a local Docker engine. The disposable Docker networks reproduce the
three observations using containers on one machine. See the [differences
between the two rigs](https://github.com/fjvbn2003/duet-lab/blob/main/docs/validation.md).

```sh
./duet-lab run valkey --json evidence.json --report report.html
```

### Changing write ownership

A [separate series](../../docs/two-host-test.md) switched both ways under
load and killed the primary six times with the link healthy. It checked
acknowledged keys, dual-primary detection, the preview before a destructive
rejoin and the saved RDB. [Transition results](transitions.json).
