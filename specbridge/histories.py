"""Bounded search over failure histories of the declared architecture (failure histories v1).

The architecture contract is turned into an explicit state machine: queue, workers, durable
store, crashes, lost ACKs, lease expiry and journal replay. Every history within the bounds is
explored breadth-first, so each reported counterexample is a shortest one. "No counterexample"
means only that none exists within the bounds and this model of the declared values.
"""
from collections import deque
from dataclasses import dataclass, replace
import json

from .core import Invalid, exact, read_file, unique_dict

MAX_MESSAGES = 3
MAX_FAULTS = 3
MAX_STATES = 2_000_000
MESSAGE_ID = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Invariant -> (intent flag, requirement wording). Order fixes the report order.
INVARIANTS = {
    "at_most_one_effect": "同一の業務IDで予約の効果は高々1回。",
    "no_lost_acknowledged": "ACK済みのメッセージは、処理が終わった時点で効果または拒否が確定している。",
    "no_oversell": "割り当てた数量の合計が初期在庫を超えない（実在庫が非負）。",
}
INTENT_FLAG = {"at_most_one_effect": "at_most_one_effect",
               "no_lost_acknowledged": "no_lost_acknowledged",
               "no_oversell": "nonnegative_stock"}
LIMITS = ("宣言したアーキテクチャ値を状態機械に写した有限範囲の探索。実装・配備の検証ではない。"
          "producer側の重複送信、ネットワーク分断、ストレージ自体の故障は扱わない。")


@dataclass(frozen=True)
class Worker:
    message: int
    pc: int
    replay: bool = False
    read: int | None = None


@dataclass(frozen=True)
class State:
    stock: int
    effects: tuple          # durable ghost: effect count per message
    rejected: frozenset     # ghost: messages decided as reject
    processed: frozenset    # durable dedup record
    journal: frozenset      # durable accept journal (before_commit + replay)
    orphaned: frozenset     # journal entries whose worker crashed
    visible: frozenset      # queue: deliverable now
    acked: frozenset        # queue: acknowledged, never delivered again
    delivered: frozenset    # delivery=once: already handed out
    workers: tuple
    faults: int


def load_bounds(root, relative, rule):
    obj = exact(json.loads(read_file(root, relative), object_pairs_hook=unique_dict),
                "schema kind rule initial_stock messages max_faults", "bounds")
    if obj["schema"] != 1 or obj["kind"] != "history_bounds":
        raise Invalid("bounds: expected schema=1, kind=history_bounds")
    if obj["rule"] != rule["id"]:
        raise Invalid(f'bounds.rule: {obj["rule"]} does not match {rule["id"]}')
    stocks, messages, faults = obj["initial_stock"], obj["messages"], obj["max_faults"]
    limit = rule["intent"]["max_stock"]
    if not isinstance(stocks, list) or not stocks or len(set(stocks)) != len(stocks) \
            or any(type(s) is not int or not 0 <= s <= limit for s in stocks):
        raise Invalid(f"bounds.initial_stock: expected unique integers in 0..{limit}")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise Invalid(f"bounds.messages: expected 1..{MAX_MESSAGES} messages")
    ids = []
    for i, m in enumerate(messages):
        exact(m, "id quantity", f"bounds.messages[{i}]")
        if not isinstance(m["id"], str) or len(m["id"]) != 1 or m["id"] not in MESSAGE_ID:
            raise Invalid(f"bounds.messages[{i}].id: expected one capital letter")
        if type(m["quantity"]) is not int or not 1 <= m["quantity"] <= limit:
            raise Invalid(f"bounds.messages[{i}].quantity: expected an integer in 1..{limit}")
        ids.append(m["id"])
    if len(set(ids)) != len(ids):
        raise Invalid("bounds.messages: business IDs must be unique (redelivery is the only duplicate source)")
    if type(faults) is not int or not 0 <= faults <= MAX_FAULTS:
        raise Invalid(f"bounds.max_faults: expected an integer in 0..{MAX_FAULTS}")
    return obj


def program(arch):
    """Operations one worker runs for one message, derived only from the declared values."""
    ops = []
    if arch["acknowledgement"] == "before_commit":
        ops.append("ack")
    if arch["dedup"] == "separate":
        ops.append("check_processed")
    if arch["stock_update"] == "read_write":
        ops.append("read_stock")
    ops.append("commit")
    if arch["dedup"] == "separate":
        ops.append("record_processed")
    if arch["acknowledgement"] == "before_commit" and arch["recovery"] == "replay":
        ops.append("journal_done")
    if arch["acknowledgement"] == "after_commit":
        ops.append("ack")
    return tuple(ops)


class Machine:
    def __init__(self, arch, bounds):
        self.arch = arch
        self.ops = program(arch)
        self.messages = [(m["id"], m["quantity"]) for m in bounds["messages"]]
        self.max_faults = bounds["max_faults"]
        self.workers = 2 if arch["execution"] == "concurrent" else 1
        self.redelivers = arch["delivery"] == "at_least_once"
        self.journaled = arch["acknowledgement"] == "before_commit" and arch["recovery"] == "replay"

    def initial(self, stock):
        n = len(self.messages)
        return State(stock, (0,) * n, frozenset(), frozenset(), frozenset(), frozenset(),
                     frozenset(range(n)), frozenset(), frozenset(), (None,) * self.workers, 0)

    def label(self, i):
        return self.messages[i][0]

    def successors(self, s):
        out = []
        for w, worker in enumerate(s.workers):
            if worker is None:
                out += self.receive(s, w)
            else:
                out += self.advance(s, w, worker)
        if s.faults < self.max_faults:
            out += self.faults(s)
        return out

    def set_worker(self, s, w, worker, **changes):
        workers = list(s.workers)
        workers[w] = worker
        return replace(s, workers=tuple(workers), **changes)

    def receive(self, s, w):
        out = []
        for i in range(len(self.messages)):
            if self.redelivers:
                if i in s.visible:
                    out.append((self.step(w, "receive", i),
                                self.set_worker(s, w, Worker(i, 0), visible=s.visible - {i})))
            elif i not in s.delivered:
                out.append((self.step(w, "receive", i),
                            self.set_worker(s, w, Worker(i, 0), delivered=s.delivered | {i},
                                            visible=s.visible - {i})))
            if i in s.orphaned:
                start = self.ops.index("ack") + 1
                out.append((self.step(w, "replay", i, "ジャーナルから再実行"),
                            self.set_worker(s, w, Worker(i, start, replay=True), orphaned=s.orphaned - {i})))
        return out

    def step(self, w, action, i, detail=""):
        entry = {"actor": f"w{w + 1}", "action": action, "message": self.label(i)}
        if detail:
            entry["detail"] = detail
        return entry

    def advance(self, s, w, k):
        op, i = self.ops[k.pc], k.message
        qty = self.messages[i][1]
        nxt = k.pc + 1

        def move(read=None, **changes):
            if nxt < len(self.ops):
                return self.set_worker(s, w, replace(k, pc=nxt, read=read if read is not None else k.read), **changes)
            t = self.set_worker(s, w, None, **changes)
            return self.release(t, k)

        if op == "ack":
            journal = s.journal | {i} if self.journaled else s.journal
            out = [(self.step(w, "ack", i), move(acked=s.acked | {i}, visible=s.visible - {i}, journal=journal))]
            if self.redelivers and s.faults < self.max_faults:
                out.append((self.step(w, "ack", i, "ACKが失われた（障害）"),
                            move(journal=journal, faults=s.faults + 1)))
            return out
        if op == "check_processed":
            if i in s.processed:
                return [(self.step(w, "check_processed", i, "処理済み → 効果を省略"), self.skip_to_ack(s, w, k))]
            return [(self.step(w, "check_processed", i, "未処理"), move())]
        if op == "read_stock":
            return [(self.step(w, "read_stock", i, f"在庫={s.stock}を読む"), move(read=s.stock))]
        if op == "commit":
            if self.arch["dedup"] == "atomic_with_stock" and i in s.processed:
                return [(self.step(w, "commit", i, "処理済み → 前回結果を返す"), move())]
            base = k.read if self.arch["stock_update"] == "read_write" else s.stock
            processed = s.processed | {i} if self.arch["dedup"] == "atomic_with_stock" else s.processed
            if qty <= base:
                effects = list(s.effects)
                effects[i] += 1
                detail = f"在庫 {s.stock} → {base - qty}（予約数 {qty}）"
                return [(self.step(w, "commit", i, detail),
                         move(stock=base - qty, effects=tuple(effects), processed=processed))]
            return [(self.step(w, "commit", i, f"在庫 {base} < 予約数 {qty} → 拒否"),
                     move(rejected=s.rejected | {i}, processed=processed))]
        if op == "record_processed":
            return [(self.step(w, "record_processed", i), move(processed=s.processed | {i}))]
        if op == "journal_done":
            return [(self.step(w, "journal_done", i), move(journal=s.journal - {i}))]
        raise AssertionError(op)

    def skip_to_ack(self, s, w, k):
        rest = [j for j in range(k.pc + 1, len(self.ops)) if self.ops[j] in ("ack", "journal_done")]
        if rest:
            return self.set_worker(s, w, replace(k, pc=rest[0]))
        return self.release(self.set_worker(s, w, None), k)

    def release(self, s, k):
        """A worker finished without the queue seeing an ACK: the lease runs out and it is redelivered."""
        i = k.message
        if self.redelivers and not k.replay and i not in s.acked and not any(
                o is not None and o.message == i for o in s.workers):
            return replace(s, visible=s.visible | {i})
        return s

    def faults(self, s):
        out = []
        for w, k in enumerate(s.workers):
            if k is None:
                continue
            i = k.message
            changes = {"faults": s.faults + 1}
            if self.redelivers and not k.replay and i not in s.acked:
                changes["visible"] = s.visible | {i}
            if self.journaled and i in s.journal:
                changes["orphaned"] = s.orphaned | {i}
            out.append((self.step(w, "crash", i, "ワーカー停止。揮発状態を失う"), self.set_worker(s, w, None, **changes)))
            if self.redelivers and not k.replay and i not in s.acked and i not in s.visible:
                out.append(({"actor": "queue", "action": "lease_expired", "message": self.label(i),
                             "detail": "処理中のメッセージが再び配信可能になる（障害）"},
                            replace(s, visible=s.visible | {i}, faults=s.faults + 1)))
        return out

    def violations(self, s, initial_stock):
        found = {}
        dup = [i for i, n in enumerate(s.effects) if n > 1]
        if dup:
            found["at_most_one_effect"] = f"業務ID {self.label(dup[0])} の効果が {s.effects[dup[0]]} 回適用された。"
        allocated = sum(n * self.messages[i][1] for i, n in enumerate(s.effects))
        if allocated > initial_stock:
            found["no_oversell"] = f"初期在庫 {initial_stock} に対し合計 {allocated} を割り当てた（記録上の在庫は {s.stock}）。"
        # Acked, undecided, and no path left that could still decide it: no worker holds it,
        # the queue will not deliver it again and no journal replay is pending.
        held = {k.message for k in s.workers if k is not None}
        lost = [i for i in sorted(s.acked) if not s.effects[i] and i not in s.rejected
                and i not in held and i not in s.visible and i not in s.orphaned]
        if lost:
            found["no_lost_acknowledged"] = f"業務ID {self.label(lost[0])} はACK済みだが効果も拒否も記録されていない。"
        return found


def explore(arch, rule, bounds):
    machine = Machine(arch, bounds)
    required = [inv for inv in INVARIANTS if rule["intent"][INTENT_FLAG[inv]]]
    found, states = {}, 0
    for stock in bounds["initial_stock"]:
        start = machine.initial(stock)
        parent = {start: None}
        queue = deque([start])
        here = {}
        while queue and len(here) < len(required):
            s = queue.popleft()
            states += 1
            for inv, reason in machine.violations(s, stock).items():
                if inv in required and inv not in here:
                    here[inv] = {"initial_stock": stock, "reason": reason, "trace": trace(parent, s)}
            for step, t in machine.successors(s):
                if t not in parent:
                    if len(parent) >= MAX_STATES:
                        raise Invalid("bounds: state space exceeds the explorer limit")
                    parent[t] = (s, step)
                    queue.append(t)
        # Shortest over all initial stocks; ties keep the earlier stock in bounds order.
        for inv, hit in here.items():
            if inv not in found or len(hit["trace"]) < len(found[inv]["trace"]):
                found[inv] = hit
    return machine, required, found, states


def trace(parent, s):
    steps = []
    while parent[s] is not None:
        s, step = parent[s]
        steps.append(dict(step))
    steps.reverse()
    seen = set()
    for step in steps:
        if step["action"] == "receive":
            if step["message"] in seen:
                step["detail"] = "再配信"
            seen.add(step["message"])
    return steps


def explore_histories(project, bounds_path, root):
    rules = project.rules
    if len(rules) != 1:
        raise Invalid("failure histories v1 supports exactly one rule per project")
    (rule_entry,) = rules.values()
    rule = rule_entry.obj
    arch_entry = project.archs[rule["context"]]
    bounds = load_bounds(root, bounds_path, rule)
    machine, required, found, states = explore(arch_entry.obj, rule, bounds)
    invariants = []
    for inv, text in INVARIANTS.items():
        item = {"id": inv, "requirement": text}
        if inv not in required:
            item["status"] = "not_required"
        elif inv in found:
            item.update(status="violated", **found[inv])
        else:
            item["status"] = "no_counterexample_within_bounds"
        invariants.append(item)
    arch = arch_entry.obj
    return {
        "schema": 1,
        "check": "failure_histories",
        "status": "counterexamples" if found else "no_counterexample_within_bounds",
        "rule": rule["id"],
        "architecture": {"file": arch_entry.path, "line": arch_entry.line,
                         **{k: arch[k] for k in ("delivery", "dedup", "acknowledgement", "recovery",
                                                 "execution", "stock_update")}},
        "program": list(machine.ops),
        "bounds": {"file": bounds_path, "initial_stock": bounds["initial_stock"],
                   "messages": bounds["messages"], "max_faults": bounds["max_faults"],
                   "workers": machine.workers},
        "explored_states": states,
        "invariants": invariants,
        "limits": LIMITS,
    }


def render_text(report):
    a, b = report["architecture"], report["bounds"]
    lines = [f'histories: {report["rule"]} @ {a["file"]}:{a["line"]} '
             f'delivery={a["delivery"]} dedup={a["dedup"]} ack={a["acknowledgement"]} recovery={a["recovery"]} '
             f'execution={a["execution"]} stock_update={a["stock_update"]}',
             f'  手順: {" → ".join(report["program"])}',
             f'  範囲: 初期在庫 {b["initial_stock"]}、メッセージ '
             + ", ".join(f'{m["id"]}({m["quantity"]})' for m in b["messages"])
             + f'、障害 ≤ {b["max_faults"]}、ワーカー {b["workers"]}、探索状態 {report["explored_states"]}']
    for item in report["invariants"]:
        lines.append(f'{item["status"].upper():32} {item["id"]}')
        if item["status"] == "violated":
            lines.append(f'  初期在庫 {item["initial_stock"]}: {item["reason"]}')
            for n, step in enumerate(item["trace"], 1):
                detail = f' — {step["detail"]}' if "detail" in step else ""
                lines.append(f'    {n}. {step["actor"]} {step["action"]} {step["message"]}{detail}')
    lines.append(f'failure_histories: {report["status"]}; {report["limits"]}')
    return "\n".join(lines)
