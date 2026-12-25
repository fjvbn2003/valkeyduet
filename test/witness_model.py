"""Explicit-state check of the protocol in bin/duetwitness. No engine, no network and no clock.

Any step may be delayed for ever. Messages may be lost, late or repeated. A node may stop at any
time and lose the tail it had not written to disk. Every reachable state is visited up to the given
bounds, and each one must satisfy two rules. A third one is checked with --ends.

  R1  A confirmed write is in the data of the node that the witness elected. "Confirmed" is a WAIT
      that returned 1, or a write accepted by a primary that may write alone.
  R2  Two primaries never both accept plain writes. This one needs the timing assumption of the
      wait W: once a replica has been detached for W, the lag limit of the old primary has closed
      its gate. A pause of the old primary breaks the assumption, so R2 is weaker than R1.
  E   A planned switch can end without a person, from every state in which one of the two recorded
      processes still runs. It says that there is a way, not how long it takes.

  python3 test/witness_model.py                      small bounds, as in `make unit`
  python3 test/witness_model.py --writes 2 --crashes 2 --generations 6 --messages 1
  python3 test/witness_model.py --ends               rule E
  python3 test/witness_model.py --mutant attached    one mutant and the steps that break it

Not covered: a stop of the node that writes alone (declared loss), operator `force`, a witness that
was restored from an old copy, and more than one replica.
"""
import argparse
import collections
import sys
import time

# mode PAIR/SOLO/SWITCH, primary, generation, (process of the primary, process of the replica)
Record = collections.namedtuple("Record", "mode prim gen prun rrun")
# role P/R/X (stopped); gate: True = writes need the replica; follow: attached to the other node
# log: writes held, in order; run: process number; view: last applied record
# closing: generation in which this node closed its gate to ask for PAIR (0 = none)
# mark: (replica process, log length) read after the gate was closed and that process was seen; ack: how much the replica confirmed to this process
# fresh: the engine still counts its replica as good; waited: detached for W; moved: FAILOVER sent in this generation
Node = collections.namedtuple("Node", "role gate follow log run view closing mark ack fresh waited moved")
# late: an acknowledgement that left the replica of node i and has not arrived
State = collections.namedtuple("State", "w n msgs late acked writes crashes")

MUTANTS = collections.OrderedDict((
    ("gate-late", "rule 1: asks for PAIR while the gate is open"),
    ("no-confirm", "rule 2: asks for PAIR before the replica has everything"),
    ("early-mark", "rule 3: compares with a position read before the current replica process was seen"),
    ("no-history", "rule 3: compares positions without checking that both nodes share one history"),
    ("old-process", "rule 3: the witness ignores which replica process was recorded"),
    ("reopen", "rule 4: reopens the gate after asking for PAIR and hearing nothing"),
    ("old-reply", "rule 5: applies a record that is not newer"),
    ("attached", "rule 6: asks for PROMOTE while attached and counts W from there"),
    ("open-start", "rule 7: a restarted process has an open gate"),
    ("resume", "rule 8: a restarted primary serves again without asking"),
    ("switch-any", "rule 9: a switch may also end with a process that was restarted as the only writer"),
    ("unheard", "rule 10: the old primary does not follow when the answer to the handover was lost"),
))
ENDS = ("unheard",)                                 # what this breaks is that a switch can end
# Bounds that are large enough to show what each mutant breaks: writes, crashes, generations, messages, switch.
SMALL = {"protocol": (1, 1, 4, 1, True), "reopen": (1, 0, 4, 1, False), "gate-late": (1, 0, 4, 1, False),
         "no-confirm": (1, 0, 4, 1, False), "early-mark": (1, 1, 4, 1, False), "old-process": (1, 1, 4, 1, False),
         "no-history": (2, 0, 4, 1, False), "old-reply": (1, 0, 4, 2, True), "attached": (1, 0, 4, 1, False), "open-start": (1, 0, 5, 1, True),
         "resume": (1, 1, 4, 1, False), "switch-any": (1, 2, 4, 1, True),
         "ends": (1, 1, 3, 1, True), "unheard": (1, 0, 3, 1, True)}
FIRST = Record("PAIR", 0, 1, 0, 0)


def start(bug=None):
    a = Node("P", True, False, (), 0, FIRST, 0, None, 0, True, False, 0)
    b = Node("R", bug != "open-start", True, (), 0, FIRST, 0, None, 0, False, False, 0)
    # With open-start the replica was restarted, and paired again, before the first step.
    return State(FIRST, (a, b), frozenset(), (None, None), frozenset(), 0, 0)


def put(nodes, i, **change):
    n = nodes[i]._replace(**change)
    return (n, nodes[1]) if i == 0 else (nodes[0], n)


def commit(w, msg, bug):
    """The witness: one compare-and-set, or None."""
    op, i, gen, run, other = msg
    # In SWITCH the node asks only after it saw a new process on the other side. The witness compares the same
    # with its last report. Here it does not, so that the rule does not rest on when that report was made.
    if op == "solo" and w.prim == i and w.gen == gen and (w.prun == run or bug == "switch-any" and w.mode == "SWITCH"):
        return Record("SOLO", i, gen + 1, run, None)
    if op == "pair" and w.mode == "SOLO" and w.prim == i and w.gen == gen and w.prun == run:
        return Record("PAIR", i, gen + 1, run, other)
    if op == "promote" and w.mode in ("PAIR", "SWITCH") and w.prim != i and w.gen == gen and (
            w.rrun == run or bug == "old-process" or bug == "switch-any" and w.mode == "SWITCH"):
        return Record("SOLO", i, gen + 1, run, None)
    if op == "finish" and w.mode == "SWITCH" and w.gen == gen:
        if (run, other) == ((w.prun, w.rrun) if i == w.prim else (w.rrun, w.prun)):
            return Record("PAIR", i, gen + 1, run, other)
    return None


def steps(s, bound, bug):
    w, ns, msgs, late, acked, writes, crashes = s

    def ask(i, op, gen, run, other=None):
        msg = (op, i, gen, run, other)
        return msgs | {msg} if gen < bound.generations and (msg in msgs or len(msgs) < bound.messages) else None

    def out(label, nodes=ns, m=msgs, l=late, a=acked, wr=writes, cr=crashes, rec=w):
        return label, State(rec, nodes, m, l, a, wr, cr)

    for i in (0, 1):
        n, o = ns[i], 1 - i
        p, v = ns[o], n.view
        mine = v.prim == i and v.prun == n.run
        # A switch cannot end any more: this process is a recorded one, the other one was restarted.
        broken_off = v.mode == "SWITCH" and p.role == "R" and p.run != (v.rrun if v.prim == i else v.prun) and (
            n.run == (v.prun if v.prim == i else v.rrun) or bug == "switch-any")
        leave = "solo" if v.prim == i else "promote"
        if n.role == "P":
            if writes < bound.writes:
                yield out("%d writes w%d" % (i, writes), put(ns, i, log=n.log + (writes,)), wr=writes + 1)
            for j, x in enumerate(n.log):
                if x not in acked and (not n.gate or n.ack > j):
                    yield out("client of %d sees w%d confirmed" % (i, x), a=acked | {x})
            if n.fresh:
                yield out("%d counts its replica as lost" % i, put(ns, i, fresh=False))
            if mine and v.mode != "SWITCH":
                m = ask(i, "solo", v.gen, n.run)
                if m is not None:
                    yield out("%d asks SOLO" % i, m=m)
            if broken_off:
                m = ask(i, leave, v.gen, n.run)
                if m is not None:
                    yield out("%d leaves the switch" % i, put(ns, i, moved=v.gen), m=m)
            if mine and v.mode == "SOLO":
                if not n.gate and n.closing != v.gen:
                    if bug == "gate-late":
                        yield out("%d will ask PAIR, gate open" % i, put(ns, i, closing=v.gen, mark=None))
                    else:
                        yield out("%d closes the gate" % i, put(ns, i, gate=True, closing=v.gen, mark=None))
                if n.gate and n.closing != v.gen:
                    yield out("%d opens the gate" % i, put(ns, i, gate=False))
                if n.gate and bug == "reopen":
                    yield out("%d opens the gate on a timeout" % i, put(ns, i, gate=False))
                if n.closing == v.gen and p.role == "R" and (n.mark is None or n.mark[0] != p.run and bug != "early-mark"):
                    yield out("%d reads its position, replica process %d" % (i, p.run), put(ns, i, mark=(p.run, len(n.log))))
                held = n.mark and (n.mark[0] == p.run or bug == "early-mark") and (len(p.log) >= n.mark[1] or bug == "no-confirm")
                # Same replication ID and link up: what the replica holds is a part of this log.
                if p.log != n.log[:len(p.log)] and bug != "no-history":
                    held = False
                if n.closing == v.gen and p.role == "R" and p.follow and held and (p.gate or bug == "open-start"):
                    m = ask(i, "pair", v.gen, n.run, p.run)
                    if m is not None:
                        yield out("%d asks PAIR" % i, m=m)
            if v.mode == "SWITCH" and mine and p.role == "R" and p.follow and p.log == n.log:
                if n.moved != v.gen:
                    # FAILOVER: the engine holds writes until the replica has everything
                    x = put(put(ns, i, role="R", follow=True, fresh=False, moved=v.gen, waited=False, ack=0), o, role="P",
                            follow=False, ack=0, fresh=True)
                    yield out("%d hands over" % i, x, l=(None, None))
                    # The target took the role and the answer was lost, so this one is the primary again. The target
                    # counts it as a replica for a while and accepts writes that nobody confirms.
                    x = put(put(ns, i, fresh=False, moved=v.gen, ack=0), o, role="P", follow=False, ack=0, fresh=True)
                    yield out("%d hands over and hears no answer" % i, x, l=(None, None))
                    yield out("%d gives up the handover" % i, put(ns, i, moved=v.gen))
            if v.mode == "SWITCH" and p.role == "R" and p.follow and (v.prim != i or n.moved == v.gen):
                # The other node was read directly: same process as recorded, follows this one.
                m = ask(i, "finish", v.gen, n.run, p.run)
                if m is not None:
                    yield out("%d asks for the end of the switch" % i, m=m)
            if v.mode == "SWITCH" and mine and p.role == "P" and p.run == v.rrun and bug != "unheard":
                yield out("%d follows the new primary" % i, put(ns, i, role="R", follow=True, fresh=False, waited=False, ack=0))
            # The recorded replica becomes a primary only through a switch, so it keeps the role in SWITCH. In PAIR it
            # reads the newer record first. A process that is not in the record gives the role up.
            stale = not mine and not (v.prim == o and v.rrun == n.run)
            if stale:
                yield out("%d gives up the primary role" % i,
                          put(ns, i, role="R", gate=True, follow=False, fresh=False, waited=False, ack=0))
        elif n.role == "R":
            if n.follow and p.role == "P":
                if n.log != p.log or p.ack != len(p.log) or not p.fresh:
                    yield out("%d copies" % i, put(put(ns, i, log=p.log), o, ack=len(p.log), fresh=True))
                if n.log != p.log or late[i] != len(p.log):
                    yield out("%d copies, answer late" % i, put(ns, i, log=p.log),
                              l=(len(p.log), late[1]) if i == 0 else (late[0], len(p.log)))
            if n.follow and v.mode == "PAIR" and v.prim == o and v.rrun == n.run:
                yield out("%d detaches" % i, put(ns, i, follow=False, waited=False))
            if broken_off and n.follow:
                yield out("%d detaches, the switch is broken" % i, put(ns, i, follow=False, waited=False))
            if broken_off and not n.follow:
                m = ask(i, leave, v.gen, n.run)
                if m is not None:
                    yield out("%d leaves the switch" % i, m=m)
            if not n.follow and v.prim == o:
                yield out("%d attaches" % i, put(ns, i, follow=True, waited=False))
            if not n.waited and not p.fresh and (not n.follow or bug == "attached"):
                yield out("%d has waited W" % i, put(ns, i, waited=True))
            if v.mode == "PAIR" and v.prim == o and (v.rrun == n.run or bug == "old-process") and (not n.follow or bug == "attached"):
                m = ask(i, "promote", v.gen, n.run)
                if m is not None:
                    yield out("%d asks PROMOTE" % i, m=m)
            if mine and v.mode == "SOLO":
                if n.follow and bug != "attached":
                    yield out("%d detaches, elected" % i, put(ns, i, follow=False, waited=False))
                elif n.waited:
                    yield out("%d becomes primary" % i, put(ns, i, role="P", gate=False, follow=False, ack=0, fresh=False))
        if late[i] is not None:
            arrived = (None, late[1]) if i == 0 else (late[0], None)
            yield out("late answer of %d arrives" % i,
                      put(ns, o, ack=max(p.ack, late[i]), fresh=True) if p.role == "P" and n.follow else
                      put(ns, o, ack=max(p.ack, late[i])) if p.role == "P" else ns, l=arrived)
        alone = w.mode == "SOLO" and w.prim == i
        if n.role != "X" and crashes < bound.crashes and not alone:
            for k in range(len(n.log) + 1):
                yield out("%d stops, keeps %d" % (i, k), put(ns, i, role="X", log=n.log[:k], run=n.run + 1, follow=False,
                                                              fresh=False, waited=False, ack=0, mark=None), cr=crashes + 1)
        if n.role == "X":
            if bug == "resume" and v.prim == i:
                yield out("%d resumes as primary" % i, put(ns, i, role="P", gate=True, view=v._replace(prun=n.run)),
                          rec=w._replace(prun=n.run) if w.prim == i else w)
            else:
                yield out("%d starts, passive" % i, put(ns, i, role="R", gate=bug != "open-start"))
        if w != v and (w.gen > v.gen or bug == "old-reply"):
            m = ("record", i, w)
            if m in msgs or len(msgs) < bound.messages:
                yield out("record sent to %d" % i, m=msgs | {m})
    for msg in msgs:
        rest = msgs - {msg}
        yield out("lost: %s" % (msg,), m=rest)
        if msg[0] == "record":
            i, v = msg[1], msg[2]
            if v.gen > ns[i].view.gen or bug == "old-reply":
                yield out("%d applies %s" % (i, tuple(v)), put(ns, i, view=v), m=rest)
        else:
            new = commit(w, msg, bug)
            if new:
                yield out("witness records %s" % (msg,), m=rest, rec=new)
                yield out("witness records %s, repeated later" % (msg,), rec=new)
    if w.mode == "PAIR" and w.gen < bound.generations and bound.switch:
        yield out("operator asks for a switch", rec=w._replace(mode="SWITCH", gen=w.gen + 1))


def broken(s):
    w = s.w
    if w.mode == "SOLO":
        n = s.n[w.prim]
        if n.run == w.prun and not s.acked <= set(n.log):
            return "R1: node %d was elected and misses confirmed %s" % (w.prim, sorted(s.acked - set(n.log)))
    a, b = s.n
    if a.role == b.role == "P" and all(not n.gate or n.fresh for n in s.n):
        return "R2: both nodes accept plain writes"
    return None


def path_to(seen, t):
    path = []
    while seen[t]:
        t, text = seen[t]
        path.append(text)
    return path[::-1]


def explore(bound, bug=None, keep=None):
    """(problem or None, steps that lead to it, states seen, whether every state was visited). KEEP gets the states."""
    first = start(bug)
    seen, queue = {first: None}, collections.deque([first])
    while queue:
        if len(seen) >= bound.states:
            return None, [], len(seen), False
        s = queue.popleft()
        for text, t in steps(s, bound, bug):
            if t in seen:
                continue
            seen[t] = (s, text)
            problem = broken(t)
            if problem:
                return problem, path_to(seen, t), len(seen), False
            queue.append(t)
    if keep is not None:
        keep.update(seen)
    return None, [], len(seen), True


def ends(bound, bug=None):
    """The same for rule E. Nobody stops and no operator acts on the way to the end."""
    seen = {}
    problem, path, count, done = explore(bound, bug, seen)
    if problem or not done:
        return problem, path, count, done
    before, good = collections.defaultdict(list), []
    for s in seen:
        if s.w.mode == "SWITCH":
            for text, t in steps(s, bound, bug):
                if " stops, " in text or text.startswith("operator"):
                    continue
                if t.w.mode != "SWITCH":
                    good.append(s)
                elif t != s:
                    before[t].append(s)
    can = set(good)
    while good:
        for s in before[good.pop()]:
            if s not in can:
                can.add(s)
                good.append(s)
    for s in seen:          # in the order in which they were found, so the first one has the shortest path
        w = s.w
        if (w.mode == "SWITCH" and w.gen < bound.generations and s not in can
                and (s.n[w.prim].run == w.prun or s.n[1 - w.prim].run == w.rrun)):
            return "E: this switch cannot end", path_to(seen, s), count, False
    return None, [], count, True


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--mutant", choices=list(MUTANTS), help="leave out one rule")
    p.add_argument("--ends", action="store_true", help="check that a switch can always end")
    p.add_argument("--writes", type=int)
    p.add_argument("--crashes", type=int)
    p.add_argument("--generations", type=int, help="ownership changes, plus 1")
    p.add_argument("--messages", type=int, help="messages under way at a time")
    p.add_argument("--no-switch", dest="switch", action="store_const", const=False)
    p.add_argument("--states", type=int, default=20000000, help="stop after this many")
    args = p.parse_args()
    args.ends = args.ends or args.mutant in ENDS
    for name, value in zip(("writes", "crashes", "generations", "messages", "switch"),
                           SMALL[args.mutant or ("ends" if args.ends else "protocol")]):
        if getattr(args, name) is None:
            setattr(args, name, value)
    t0 = time.time()
    problem, path, count, done = (ends if args.ends else explore)(args, args.mutant)
    print("%s: %s, %d states, %s, %.0f s" % (args.mutant or ("ends" if args.ends else "protocol"), problem or "no violation", count,
                                              "all visited" if done else "stopped", time.time() - t0))
    for step in path:
        print("  " + step)
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
