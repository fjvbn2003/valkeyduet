# Fault runs of the witness

[Guide](../../docs/witness.md) · [All results](README.md)

`test/witness-faults.py` tries to break the automatic failover of
`bin/duetwitness`. This page contains only what was run.

463 runs, 2026-12-25 (UTC), 0 failed. No write that `WAIT` had confirmed was missing,
on the surviving primary or on its replica: 431188 confirmed writes. In no sample was a
write gate open outside `SOLO`. The runs still lost plain writes, and in some of them both
nodes accepted writes at the same time. See [what the runs show](#what-the-runs-show).

The tested files, SHA-256:

```text
a44c0e34df13c4cb82358f599d21b3c798068e9ffce03cb9cb7d0b650eebe1b9  bin/duetwitness
95019bab84e58cc722ff8c1ffeb882c4d91ca51e29f0c603eb7e067f78f2d542  bin/valkeyduet
```

Two things on this page come from an earlier `bin/duetwitness`
(`b6ae40c08caaed692153b22c87f400af9d77e422c48462f847cadda23bb3f68b`) and were not repeated:
the [excerpts of agent logs](witness-faults-detail.txt) and the table
[The checks can fail](#the-checks-can-fail). A first campaign of 404 runs with that version
also had no failure. It did not have the last two tests of the summary, which that version
does not pass, so its log was replaced.

## Setup

- One arm64 machine with 10 CPUs, macOS, Docker Desktop with engine 29.7.2 and
  7.7 GiB for its VM. Valkey 9.2.2, `duetwitness` 0.1.0. The exact versions are in
  the header of each part of the log.
- One rig is nine containers at most: two Valkey nodes, an agent for each, the
  witness, a recorder between agents and witness, a client, a balancer and, for F12
  and the last two switch tests, a relay between the nodes. The node link, each witness link and each client link
  is a network of its own. Links are cut by dropping packets, so nobody gets a
  reset. Only for the lost answer the relay closes the connection.
- The client writes to both nodes all the time, 100 `SET` with `WAIT 1` and 100
  plain `SET` a second for each node, and records every request and reply. One late
  answer counts like any other. The two runs of an hour use 10 instead of 100.
- The fault comes at a random point of the agents' one-second rhythm.
- Up to nine rigs ran at a time. The load of the Docker VM was at most 20.4. A sleep
  of 10 ms ended at most 170 ms late. Other containers ran on the same machine.

This was not done: two or three real machines, a real VM pause, real power loss, 100
runs of each test, HAProxy, Podman, x86_64. The number F15 is not used.

## Summary

"Both" is the time in which both nodes accepted writes. Plain writes are those that
`WAIT` did not confirm. Their loss is expected and was counted.

| Test | What was done | Runs | Confirmed writes missing | Plain writes lost | Both |
| --- | --- | ---: | ---: | ---: | --- |
| F1 | Kill the primary: alone, with its agent, or back at once | 21 | 0 of 17511 | 0 | 0 |
| F2, 5 s | Freeze the primary and its agent, writes queued | 21 | 0 of 20454 | 843 | 0 |
| F2, 30 s | The same | 34 | 0 of 28231 | 3001 | 27 runs, up to 0.14 s |
| F2, 120 s | The same | 24 | 0 of 19455 | 5187 | 20 runs, up to 0.19 s |
| F2, clock stopped | 30 s that Valkey and the agent do not notice | 23 | 0 of 11126 | 14683 | 23 runs, up to 6.2 s |
| F3 | Cut the link during an 18 s script, 3 s scripts, or a rewrite of 100 MB | 12 | 0 of 10892 | 1597 | 8 runs, up to 0.9 s |
| F4 | Set the clock of the primary's Valkey back 60 s during a cut | 40 | 0 of 22688 | 11735 | 0 |
| F5 | Cut only the node link for 20 s | 20 | 0 of 15268 | 0 | 0 |
| F6 | Lose or delay the witness's answers | 18 | 0 of 18015 | 0 | 0 |
| F7 | Kill the agent before and after each change and step | 26 | 0 of 34161 | 1247 | 0 |
| F8 | Kill the replica, cut off its last second, restart it, kill the primary | 10 | 0 of 13296 | 0 | 0 |
| F9 | Power cut inside the witness's write, damaged file, full disk | 31 | 0 of 26286 | 2489 | 0 |
| F10 | Restore an old file of the witness | 26 | 0 of 18027 | 57863 | 20 runs, 10.0 to 11.0 s |
| F11 | Repeated and forged requests, old answers, a flood of old requests | 20 | 0 of 24263 | 0 | 0 |
| F12, agent running | Hand over the replica's last acknowledgements late | 20 | 0 of 6662 | 10407 | 0 |
| F12, agent dead | The same with only the write gate left | 20 | 0 of 7382 | 33742 | 12 runs, 0.6 to 14.1 s |
| F13 | Lose one direction of each link, or 30 % on the node link | 14 | 0 of 26432 | 0 | 0 |
| F13, 1 h | Cut and restore every 30 s, 60 times: node link, witness links | 2 | 0 of 53180 | 0 | 0 |
| F14 | Old connections through a balancer | 9 | 0 of 8599 | 13168 | 0 |
| F16 | Stop all three and start in each order, or reboot in turn | 12 | 0 of 12136 | 0 | 0 |
| Switch | Kill or restart a node, or kill both agents, during a planned switch | 20 | 0 of 23518 | 0 | 0 |
| Switch, server lost | Lose one server for good just before the handover, then `force` the other | 20 | 0 of 6761 | 0 | 0 |
| Switch, answer lost | Lose the answer to the handover, so that both nodes are primaries | 20 | 0 of 6845 | 0 | 0 |

## What the runs show

1. **F1.** After the death of the primary no write was accepted for 14.1 to 15.0 s,
   median 14.4 s in 21 runs.
2. **F4.** With both links cut and the clock 60 s back the agent closed the old primary
   in time in 20 of 20 runs, and only one agent answered 200 on `/primary`. With only
   the node link cut the primary went on in 20 of 20 runs. Nobody was replaced.
3. **F2.** An old primary that wakes up after 30 or 120 s accepts the writes that are
   queued on its connections, until its agent has looked once. That took up to 186 ms in
   58 runs. If the machine does not notice the pause, neither the agent nor Valkey can
   know. Then the old primary goes on for about `--cut-after`: 4.5 to 6.2 s in 20
   isolated runs.
4. **F12.** With the agent running, late acknowledgements neither kept the old primary
   open nor opened it again, in 20 of 20 runs. With a dead agent only Valkey's own
   limit is left, and one old acknowledgement every 3 s keeps it open for as long as they
   come. Both nodes accepted writes in 12 of 20 runs, for up to 14.1 s.
5. **F10.** While only the stale node reaches the restored witness, two primaries cannot
   be prevented. When all links worked again the witness froze and the node with the
   other record was closed to clients. Both had accepted writes for another 0.3 to
   1.0 s by then, median 0.9 s ([each run](witness-faults-f10.txt)). `init` refused and `force` ended it in 20 of 20 runs.
   When both nodes reached the old copy it froze at once, in 6 of 6 runs.
6. **F11.** With 1691 to 2229 repeated old requests a second the replica still took over,
   in 10 of 10 runs.
7. **What a person has to do.** After all three machines stopped, no order of starting
   them made a node accept writes. `force` was needed in 6 of 6 runs, and in 3 of 6 with
   a reboot in turn. The same holds when the primary dies before a restarted replica is
   in `PAIR` again (F8, 5 of 5 runs). A node that died or was restarted during a planned
   switch did not need `force` once it was back, in 16 of 16 runs.
8. **A server that is lost during the handover.** The old primary waits for the lost
   server without an end. After `force` it was the primary again within 1.1 to 1.8 s in
   10 of 10 runs. When the other node was forced, it became the primary after 11.6 to
   12.0 s, which includes `--wait`.
9. **The answer to the handover is lost.** Both nodes are primaries then and the old one
   refuses writes. It follows the new one, and the switch ended 1.7 to 3.1 s after the
   loss in 20 of 20 runs, without a person. These copies were small. The old primary
   copies everything, so with a large data set nobody accepts writes for longer.

[Excerpts of the logs](witness-faults-detail.txt) for 2, 3, 4 and 5, from the earlier version.

## The checks can fail

Each line is a temporary copy of `bin/duetwitness` with one rule taken out.
[Log](witness-faults-broken.log). The copies were made of the earlier version named above.

| Rule taken out | Test | Result |
| --- | --- | --- |
| The process of the replica is not compared | F8 early, 6 runs | 5 failed: 100 to 103 confirmed writes missing in 4, promoted without a new `PAIR` in 2 |
| The gate opens again when no answer came | F6 pair, 3 runs | 3 failed: gate open while the record said `PAIR` |
| The witness answers before the record is on disk | F9 after-reply, 2 runs | 2 failed: the pair did not come back, because the record was gone |
| No waiting time before the promotion | F2 of 5 s, isolated, 3 runs | Not a failure: both nodes accepted writes for up to 3 ms in 2 runs, because the agent closes the old primary. The waiting time matters when that agent is dead |
| Contact is taken from the lag that Valkey reports, and an acknowledgement opens a closed node | F4, F12, F2 of 30 s, isolated, 8 runs | Both nodes accepted writes for 50.1 and 50.7 s in F4, up to 8.8 s in F12, up to 6.1 s in F2 |
| Another record with the same generation is not noticed | F10 stale-only, 2 runs | Both nodes were still primary 20 s after all links were back, and both answered 200 on `/primary` |

The last part of that log is the earlier version itself in the two newest tests. It failed
in 6 of 6 runs: the old primary did not get its role back within 25 s of `force`, and the
switch whose answer was lost did not end within 25 s.

The time in which both nodes accept writes is counted and does not make a run fail in F2,
F3, F4, F10, F12 and F14. `test/test_witness_faults.py` checks the counting itself,
without containers.

## Limits of the checks

- All parts share one kernel and one clock. F4 and the stopped clock use a small
  library that changes the time that one process sees. In "clock stopped" the agent
  and Valkey see no lost time. The kernel under them does.
- "Power cut" of the witness is a kill at a chosen step. What was not synced by then is
  thrown away, or kept. "Machine" is the Valkey container and its agent. Killing a
  container keeps the page cache, so the last second of a file is lost only where a
  test cuts it off (F8).
- F14 uses a small balancer written for the test. It asks `/primary` once a second,
  marks a node down after two failures and leaves open connections alone.
- The gate of a node is read over a client connection, ten times a second. While an
  agent has closed the node to clients nothing is read.
- After `force` the check runs against the node that was forced. That was the recorded
  primary.
- F13 with 30 % loss and the one-hour runs drop packets at random or on a timer. No
  packet was delayed or reordered.
- F10 does not check that the record never goes back, because the test itself does that.

## Every variant

"No accepted write" is the longest time without one in a run. It includes the time
that a person would have needed for `force`, which the script gives after 5 s, and
the time of the fault itself. "Load, late" is the highest load of the Docker VM and
the latest end of a sleep of 10 ms.

| Test | Variant | Runs | Failed | Confirmed writes, missing | Plain writes, lost | Both nodes accepted: runs, longest | No accepted write, median (min to max) | Load, late |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| f1 | process | 7 | 0 | 5895, 0 | 12483, 0 | 0 | 14466 ms (14188 to 14916) | 11.1, 18 ms |
| f1 | machine | 7 | 0 | 5823, 0 | 12441, 0 | 0 | 14435 ms (14143 to 14953) | 11.4, 24 ms |
| f1 | restart | 7 | 0 | 5793, 0 | 12114, 0 | 0 | 14310 ms (14150 to 14810) | 10.7, 63 ms |
| f2-5 | links-up | 7 | 0 | 9178, 0 | 11591, 0 | 0 | 5065 ms (5059 to 14824) | 16.1, 34 ms |
| f2-5 | link-cut | 7 | 0 | 5535, 0 | 12829, 456 | 0 | 9458 ms (5055 to 9781) | 16.9, 64 ms |
| f2-5 | isolated | 7 | 0 | 5741, 0 | 17166, 387 | 0 | 10509 ms (9682 to 14737) | 13.4, 30 ms |
| f2-30 | links-up | 7 | 0 | 5849, 0 | 28907, 1 | 1, 0 ms | 15128 ms (14354 to 15659) | 12.7, 32 ms |
| f2-30 | link-cut | 7 | 0 | 5676, 0 | 29103, 686 | 6, 33 ms | 14908 ms (14304 to 15580) | 12.0, 21 ms |
| f2-30 | isolated | 20 | 0 | 16706, 0 | 102502, 2314 | 20, 136 ms | 14958 ms (14365 to 15547) | 20.0, 139 ms |
| f2-120 | links-up | 2 | 0 | 1767, 0 | 26630, 0 | 0 | 14976 ms (14480 to 15473) | 7.4, 10 ms |
| f2-120 | link-cut | 2 | 0 | 1643, 0 | 27036, 428 | 2, 36 ms | 15358 ms (15240 to 15477) | 9.3, 18 ms |
| f2-120 | isolated | 20 | 0 | 16045, 0 | 288068, 4759 | 18, 186 ms | 15194 ms (14222 to 15490) | 17.8, 170 ms |
| f2-vm | isolated | 20 | 0 | 9655, 0 | 106466, 14329 | 20, 6228 ms | 15579 ms (14361 to 16009) | 19.1, 98 ms |
| f2-vm | link-cut | 3 | 0 | 1471, 0 | 11726, 354 | 3, 119 ms | 15547 ms (15115 to 15711) | 12.7, 22 ms |
| f3 | lua | 2 | 0 | 1517, 0 | 4889, 106 | 2, 902 ms | 15125 ms (14925 to 15326) | 12.9, 31 ms |
| f3 | lua-isolated | 2 | 0 | 1740, 0 | 5186, 21 | 2, 91 ms | 15113 ms (14360 to 15866) | 12.0, 42 ms |
| f3 | slow-loop | 2 | 0 | 1617, 0 | 5279, 192 | 2, 25 ms | 14686 ms (14271 to 15102) | 12.3, 27 ms |
| f3 | slow-loop-isolated | 2 | 0 | 1833, 0 | 5397, 230 | 2, 295 ms | 15256 ms (14862 to 15651) | 12.6, 37 ms |
| f3 | aof-rewrite | 2 | 0 | 2018, 0 | 7996, 0 | 0 | 1108 ms (1044 to 1173) | 12.1, 20 ms |
| f3 | aof-rewrite-isolated | 2 | 0 | 2167, 0 | 6907, 1048 | 0 | 10121 ms (10107 to 10135) | 12.2, 31 ms |
| f4 | isolated | 20 | 0 | 9914, 0 | 168765, 11735 | 0 | 9508 ms (8992 to 10900) | 20.4, 92 ms |
| f4 | link-cut | 20 | 0 | 12774, 0 | 181163, 0 | 0 | 76 ms (45 to 286) | 19.2, 134 ms |
| f5 | at-primary | 10 | 0 | 7622, 0 | 30148, 0 | 0 | 16 ms (13 to 27) | 11.0, 29 ms |
| f5 | at-replica | 10 | 0 | 7646, 0 | 30192, 0 | 0 | 15 ms (14 to 39) | 11.1, 25 ms |
| f6 | solo | 3 | 0 | 2292, 0 | 4194, 0 | 0 | 8079 ms (7789 to 8756) | 11.7, 19 ms |
| f6 | pair | 3 | 0 | 4198, 0 | 5427, 0 | 0 | 8436 ms (8426 to 8439) | 11.4, 10 ms |
| f6 | pair-late | 3 | 0 | 2799, 0 | 5646, 0 | 0 | 3542 ms (3536 to 3558) | 11.5, 16 ms |
| f6 | promote | 3 | 0 | 2350, 0 | 3830, 0 | 0 | 20329 ms (19958 to 20534) | 11.5, 17 ms |
| f6 | promote-late | 3 | 0 | 4076, 0 | 6034, 0 | 0 | 1143 ms (107 to 1169) | 10.5, 24 ms |
| f6 | finish | 3 | 0 | 2300, 0 | 2303, 0 | 0 | 641 ms (441 to 856) | 12.0, 8 ms |
| f7 | solo-before | 2 | 0 | 1700, 0 | 4082, 1247 | 0 | 9021 ms (8552 to 9490) | 17.6, 26 ms |
| f7 | solo-after | 2 | 0 | 1605, 0 | 4643, 0 | 0 | 1099 ms (425 to 1773) | 20.2, 97 ms |
| f7 | solo-open | 2 | 0 | 1685, 0 | 4778, 0 | 0 | 1547 ms (1429 to 1665) | 19.2, 30 ms |
| f7 | pair-close | 2 | 0 | 3651, 0 | 4324, 0 | 0 | 2494 ms (2125 to 2863) | 18.8, 43 ms |
| f7 | pair-before | 2 | 0 | 3732, 0 | 4344, 0 | 0 | 2694 ms (2552 to 2837) | 15.9, 24 ms |
| f7 | pair-after | 2 | 0 | 3805, 0 | 4452, 0 | 0 | 2716 ms (2524 to 2909) | 18.3, 94 ms |
| f7 | promote-detach | 2 | 0 | 1866, 0 | 3606, 0 | 0 | 18801 ms (18786 to 18816) | 14.1, 46 ms |
| f7 | promote-before | 2 | 0 | 1710, 0 | 3743, 0 | 0 | 18579 ms (18447 to 18712) | 12.8, 20 ms |
| f7 | promote-after | 2 | 0 | 1791, 0 | 3679, 0 | 0 | 18457 ms (18344 to 18571) | 12.9, 19 ms |
| f7 | promote-lead | 2 | 0 | 1630, 0 | 5744, 0 | 0 | 14626 ms (14377 to 14876) | 12.2, 20 ms |
| f7 | switch-hand | 2 | 0 | 3439, 0 | 3441, 0 | 0 | 618 ms (259 to 977) | 12.7, 43 ms |
| f7 | finish-before | 2 | 0 | 3823, 0 | 3834, 0 | 0 | 737 ms (699 to 776) | 12.4, 28 ms |
| f7 | finish-after | 2 | 0 | 3724, 0 | 3716, 0 | 0 | 361 ms (244 to 479) | 13.3, 30 ms |
| f8 | early | 5 | 0 | 5800, 0 | 6660, 0 | 0 | 33185 ms (31692 to 34072) | 10.7, 38 ms |
| f8 | paired | 5 | 0 | 7496, 0 | 13236, 0 | 0 | 14231 ms (14141 to 14836) | 11.0, 66 ms |
| f9 | before-fsync | 2 | 0 | 1583, 0 | 5222, 0 | 0 | 38 ms (35 to 42) | 14.1, 23 ms |
| f9 | before-fsync-kept | 2 | 0 | 1550, 0 | 5383, 0 | 0 | 35 ms (34 to 37) | 13.4, 20 ms |
| f9 | before-rename | 2 | 0 | 1631, 0 | 5473, 0 | 0 | 21 ms (17 to 25) | 12.7, 16 ms |
| f9 | before-rename-kept | 2 | 0 | 1766, 0 | 5688, 0 | 0 | 43 ms (40 to 46) | 13.0, 23 ms |
| f9 | before-dirsync | 2 | 0 | 1660, 0 | 4682, 597 | 0 | 4990 ms (21 to 9959) | 12.5, 24 ms |
| f9 | before-dirsync-kept | 2 | 0 | 1773, 0 | 5631, 0 | 0 | 25 ms (22 to 29) | 12.4, 17 ms |
| f9 | before-reply | 2 | 0 | 1774, 0 | 5481, 0 | 0 | 30 ms (27 to 34) | 12.0, 28 ms |
| f9 | before-reply-kept | 2 | 0 | 1681, 0 | 5258, 0 | 0 | 33 ms (22 to 44) | 13.4, 63 ms |
| f9 | after-reply | 2 | 0 | 1593, 0 | 5255, 0 | 0 | 35 ms (29 to 41) | 10.9, 26 ms |
| f9 | after-reply-kept | 2 | 0 | 1432, 0 | 5223, 0 | 0 | 27 ms (25 to 29) | 11.3, 18 ms |
| f9 | corrupt-short | 2 | 0 | 1821, 0 | 2783, 0 | 0 | 9455 ms (9122 to 9789) | 12.5, 46 ms |
| f9 | corrupt-bytes | 2 | 0 | 1676, 0 | 2581, 0 | 0 | 9596 ms (9211 to 9981) | 12.0, 20 ms |
| f9 | corrupt-gen | 2 | 0 | 1893, 0 | 2823, 0 | 0 | 8803 ms (8437 to 9169) | 13.8, 25 ms |
| f9 | corrupt-empty | 2 | 0 | 1803, 0 | 2758, 0 | 0 | 9023 ms (8445 to 9602) | 12.1, 25 ms |
| f9-full | full | 3 | 0 | 2650, 0 | 6111, 1892 | 0 | 8933 ms (8708 to 9361) | 11.9, 20 ms |
| f10 | stale-only | 20 | 0 | 6088, 0 | 127196, 57863 | 20, 11049 ms | 45 ms (26 to 82) | 16.6, 107 ms |
| f10 | both | 6 | 0 | 11939, 0 | 32282, 0 | 0 | 17 ms (15 to 20) | 10.9, 10 ms |
| f11 | pair | 10 | 0 | 12878, 0 | 12872, 0 | 0 | 581 ms (51 to 954) | 9.2, 10 ms |
| f11 | flood | 10 | 0 | 11385, 0 | 29509, 0 | 0 | 14423 ms (14283 to 14869) | 10.6, 17 ms |
| f12 | agent-alive | 20 | 0 | 6662, 0 | 69544, 10407 | 0 | 9994 ms (8945 to 10966) | 16.2, 66 ms |
| f12 | agent-dead | 20 | 0 | 7382, 0 | 97609, 33742 | 12, 14105 ms | 3039 ms (35 to 9660) | 20.4, 138 ms |
| f13 | p>r | 2 | 0 | 1806, 0 | 6536, 0 | 0 | 28 ms (20 to 37) | 10.7, 37 ms |
| f13 | r>p | 2 | 0 | 1512, 0 | 6309, 0 | 0 | 23 ms (18 to 29) | 10.6, 9 ms |
| f13 | agent-p>w | 2 | 0 | 5375, 0 | 5377, 0 | 0 | 25 ms (16 to 34) | 12.2, 18 ms |
| f13 | w>agent-p | 2 | 0 | 5548, 0 | 5546, 0 | 0 | 16 ms (15 to 17) | 11.2, 11 ms |
| f13 | agent-r>w | 2 | 0 | 5404, 0 | 5401, 0 | 0 | 16 ms (15 to 18) | 11.9, 7 ms |
| f13 | w>agent-r | 2 | 0 | 5426, 0 | 5427, 0 | 0 | 23 ms (17 to 30) | 10.1, 15 ms |
| f13 | link-loss-30 | 2 | 0 | 1361, 0 | 5601, 0 | 0 | 45 ms (16 to 74) | 9.2, 63 ms |
| f13-flap | link | 1 | 0 | 16763, 0 | 45771, 0 | 0 | 177 ms (177 to 177) | 8.5, 132 ms |
| f13-flap | witness-links | 1 | 0 | 36417, 0 | 36415, 0 | 0 | 222 ms (222 to 222) | 8.7, 81 ms |
| f14 | isolated | 3 | 0 | 2368, 0 | 29959, 6234 | 0 | 10168 ms (9912 to 10950) | 12.6, 43 ms |
| f14 | isolated-agent-dead | 3 | 0 | 2808, 0 | 26135, 6934 | 0 | 9302 ms (9201 to 9400) | 11.5, 29 ms |
| f14 | switch | 3 | 0 | 3423, 0 | 6204, 0 | 0 | 94 ms (77 to 866) | 11.4, 23 ms |
| switch | kill-primary | 4 | 0 | 3355, 0 | 5349, 0 | 0 | 24455 ms (23901 to 24955) | 9.6, 63 ms |
| switch | kill-replica | 4 | 0 | 2960, 0 | 3321, 0 | 0 | 14474 ms (13369 to 23830) | 9.6, 37 ms |
| switch | kill-both-agents | 4 | 0 | 7832, 0 | 7829, 0 | 0 | 248 ms (51 to 796) | 12.0, 7 ms |
| switch | restart-primary | 4 | 0 | 3610, 0 | 5611, 0 | 0 | 12481 ms (12166 to 13199) | 10.8, 21 ms |
| switch | restart-replica | 4 | 0 | 5761, 0 | 6208, 0 | 0 | 2313 ms (2175 to 2414) | 10.6, 17 ms |
| switch-lost | force-primary | 10 | 0 | 3172, 0 | 14730, 0 | 0 | 12021 ms (12009 to 13025) | 11.4, 14 ms |
| switch-lost | force-replica | 10 | 0 | 3589, 0 | 18897, 0 | 0 | 22696 ms (22363 to 23398) | 10.6, 15 ms |
| switch-unheard | answer-lost | 20 | 0 | 6845, 0 | 19318, 0 | 0 | 1548 ms (1018 to 2102) | 11.4, 7 ms |
| f16 | all-wpr | 1 | 0 | 816, 0 | 1010, 0 | 0 | 39563 ms (39563 to 39563) | 11.9, 26 ms |
| f16 | all-wrp | 1 | 0 | 823, 0 | 1074, 0 | 0 | 39209 ms (39209 to 39209) | 11.7, 21 ms |
| f16 | all-pwr | 1 | 0 | 773, 0 | 921, 0 | 0 | 39271 ms (39271 to 39271) | 13.2, 24 ms |
| f16 | all-prw | 1 | 0 | 797, 0 | 950, 0 | 0 | 38492 ms (38492 to 38492) | 11.7, 15 ms |
| f16 | all-rwp | 1 | 0 | 724, 0 | 931, 0 | 0 | 39444 ms (39444 to 39444) | 8.9, 23 ms |
| f16 | all-rpw | 1 | 0 | 779, 0 | 1035, 0 | 0 | 39795 ms (39795 to 39795) | 8.7, 29 ms |
| f16 | rolling-wpr | 1 | 0 | 1344, 0 | 1846, 0 | 0 | 38966 ms (38966 to 38966) | 9.4, 34 ms |
| f16 | rolling-wrp | 1 | 0 | 1647, 0 | 3501, 0 | 0 | 15019 ms (15019 to 15019) | 10.7, 23 ms |
| f16 | rolling-pwr | 1 | 0 | 876, 0 | 1352, 0 | 0 | 45452 ms (45452 to 45452) | 12.2, 18 ms |
| f16 | rolling-prw | 1 | 0 | 732, 0 | 1228, 0 | 0 | 44935 ms (44935 to 44935) | 11.9, 9 ms |
| f16 | rolling-rwp | 1 | 0 | 1725, 0 | 3582, 0 | 0 | 14187 ms (14187 to 14187) | 9.3, 17 ms |
| f16 | rolling-rpw | 1 | 0 | 1100, 0 | 3439, 0 | 0 | 14138 ms (14138 to 14138) | 6.4, 12 ms |

## Run it again

```sh
test/witness-faults.py --list
test/witness-faults.py f1:20 f5:20
test/witness-faults.py --slot 2 --out runs.jsonl --evidence logs f8:20
test/witness-faults.py --table runs.jsonl
```

It needs Docker, the Valkey image, `python:3.12-alpine`, an image with `nft` and for
the clock tests one with `gcc`. It pulls nothing. The commands of these runs, with
`--slot` and `--out` left out, in the order of [the log](witness-faults.log):

| Arguments |
| --- |
| `f13-flap/link:1` |
| `f13-flap/witness-links:1` |
| `f10/stale-only:20` |
| `f4/isolated:20` |
| `f4/link-cut:20` |
| `f2-120/isolated:10` |
| `f2-120/isolated:10` |
| `f12/agent-alive:20 f12/agent-dead:20` |
| `f2-30/isolated:20` |
| `f2-vm/isolated:20 f2-vm/link-cut:3` |
| `f7:26` |
| `f2-5:21 f2-30/links-up:7 f2-30/link-cut:7` |
| `f9:28 f9-full:3` |
| `f14:9 f3:12` |
| `f16:12 switch:20` |
| `f1:21 f5:20` |
| `f6:18 f8:10` |
| `f13:14 f11/pair:10 f11/flood:10` |
| `f10/both:6 f2-120/link-cut:2 f2-120/links-up:2` |
| `switch-lost:20` |
| `switch-unheard:20` |
