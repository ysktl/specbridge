"""Read Markdown contracts and report falsifiable architecture gaps."""
from dataclasses import dataclass
import json
from pathlib import Path
import re

RULE_ID = re.compile(r"RULE-[A-Z][A-Z0-9]*-[0-9]{3,}\Z")
REQ_ID = re.compile(r"(?:FR|NFR)-[0-9]{3,}\Z")
HEADING = re.compile(r"^#{1,6}\s+((?:FR|NFR)-[0-9]{3,})(?:\s|$)")
TABLE_REQ = re.compile(r"^\s*\|\s*((?:FR|NFR)-[0-9]{3,})\s*\|")
CONTEXT = re.compile(r"[a-z][a-z0-9_-]*\Z")
SYMBOL = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*\Z")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


@dataclass(frozen=True)
class Finding:
    code: str
    file: str
    line: int
    rule: str
    reason: str
    witness: str
    proposal: str


class Invalid(ValueError):
    pass


@dataclass(frozen=True)
class Located:
    obj: dict
    path: str
    line: int


@dataclass(frozen=True)
class Project:
    manifest: dict
    requirements: set
    archs: dict
    rules: dict


def unique_dict(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid(f"duplicate key: {key}")
        result[key] = value
    return result


def exact(obj, expected, where):
    if not isinstance(obj, dict) or set(obj) != set(expected.split()):
        raise Invalid(f"{where}: exact keys required: {expected}")
    return obj


def choices(obj, catalog):
    for key, allowed in catalog.items():
        if not isinstance(obj[key], str) or obj[key] not in allowed:
            raise Invalid(f"{key}: expected one of {', '.join(allowed)}")


def is_int(value):
    return type(value) is int


def checked_path(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise Invalid("path must be a repository-relative POSIX path")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise Invalid(f"unsafe path: {relative}")
    full = (root / rel).resolve()
    if not full.is_relative_to(root) or not full.is_file():
        raise Invalid(f"file missing or outside repository: {relative}")
    return full


def read_file(root, relative):
    path = checked_path(root, relative)
    if path.stat().st_size > 1_048_576:
        raise Invalid(f"{relative}: exceeds 1 MiB")
    return path.read_text(encoding="utf-8")


def scan_markdown(text):
    """Yield relevant fences and headings outside fenced code. No Markdown execution."""
    active, content, start = None, [], 0
    for no, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if active is not None:
            opening, info = active
            if match and match[1][0] == opening[0] and len(match[1]) >= len(opening) and not match[2].strip():
                if info == "specbridge":
                    yield "contract", start, "\n".join(content)
                active, content = None, []
            elif info == "specbridge":
                content.append(line)
            continue
        if match:
            active = (match[1], match[2].strip())
            start = no
        else:
            h = HEADING.match(line) or TABLE_REQ.match(line)
            if h:
                yield "requirement", no, h[1]
    if active is not None and active[1] == "specbridge":
        raise Invalid(f"line {start}: unclosed specbridge fence")


def contract_blocks(root, path):
    return [
        (line, json.loads(value, object_pairs_hook=unique_dict))
        for kind, line, value in scan_markdown(read_file(root, path))
        if kind == "contract"
    ]


def validate_architecture(obj):
    exact(obj, "kind context delivery dedup acknowledgement recovery execution stock_update native_stock_max", "architecture")
    if obj["kind"] != "architecture" or not isinstance(obj["context"], str) or not CONTEXT.fullmatch(obj["context"]):
        raise Invalid("expected architecture contract and valid context ID")
    choices(obj, {
        "delivery": ("once", "at_least_once"),
        "dedup": ("none", "separate", "atomic_with_stock"),
        "acknowledgement": ("before_commit", "after_commit"),
        "recovery": ("none", "replay"),
        "execution": ("serial", "concurrent"),
        "stock_update": ("read_write", "atomic_conditional"),
    })
    if not is_int(obj["native_stock_max"]) or obj["native_stock_max"] < 0:
        raise Invalid("native_stock_max must be a non-negative integer")


def validate_rule(root, obj, reqs):
    exact(obj, "kind id context requirements intent model refs", "rule")
    if obj["kind"] != "rule" or not isinstance(obj["id"], str) or not RULE_ID.fullmatch(obj["id"]):
        raise Invalid("expected rule contract and stable RULE-... ID")
    req = obj["requirements"]
    if not isinstance(req, list) or not req or any(not isinstance(x, str) or not REQ_ID.fullmatch(x) or x not in reqs for x in req) or len(set(req)) != len(req):
        raise Invalid("requirements must contain unique, declared FR/NFR IDs")
    if not isinstance(obj["context"], str) or not CONTEXT.fullmatch(obj["context"]):
        raise Invalid("invalid rule context ID")
    intent = exact(obj["intent"], "at_most_one_effect no_lost_acknowledged nonnegative_stock max_stock", "intent")
    for key in ("at_most_one_effect", "no_lost_acknowledged", "nonnegative_stock"):
        if type(intent[key]) is not bool:
            raise Invalid(f"{key} must be boolean")
    if not is_int(intent["max_stock"]) or intent["max_stock"] < 0:
        raise Invalid("max_stock must be a non-negative integer")
    model = exact(obj["model"], "delivery crash_between_ack_and_commit execution stock_max", "model")
    choices(model, {"delivery": ("once", "at_least_once"), "execution": ("serial", "concurrent")})
    if type(model["crash_between_ack_and_commit"]) is not bool:
        raise Invalid("crash_between_ack_and_commit must be boolean")
    if not is_int(model["stock_max"]) or model["stock_max"] < 0:
        raise Invalid("model stock_max must be a non-negative integer")
    for stage, suffix in (("lean", ".lean"), ("c", ".c"), ("scala", ".scala")):
        refs = exact(obj["refs"], "lean c scala", "refs")
        value = refs[stage]
        if not isinstance(value, str) or value.count("#") != 1:
            raise Invalid(f"{stage}: expected path#symbol")
        path, symbol = value.split("#")
        if not path.endswith(suffix) or not SYMBOL.fullmatch(symbol):
            raise Invalid(f"{stage}: incorrect path extension or symbol")
        checked_path(root, path)


def analyze(rule, arch, path, line):
    intent, model = rule["intent"], rule["model"]
    seen = []

    def add(code, reason, witness, proposal):
        seen.append(Finding(code, path, line, rule["id"], reason, witness, proposal))

    if intent["at_most_one_effect"] and arch["delivery"] == "at_least_once":
        if arch["dedup"] != "atomic_with_stock":
            add("ARCH001", f'{arch["context"]}: delivery=at_least_once, dedup={arch["dedup"]}',
                "配送Aで在庫を減算 → ACKが消失 → 同じAを再配信 → もう一度減算。別書きの重複記録ではクラッシュ窓が残る。",
                "業務IDの重複記録と在庫更新を同一の原子的処理にし、再配信時は前回結果を返す。")
        if model["delivery"] != "at_least_once":
            add("SPEC001", "Leanモデルの宣言は単回配送。運用側は再配信あり。",
                "同じ業務IDを2回渡す履歴が証明の対象外。",
                "業務ID・処理済み状態・再配信遷移をLeanに追加し、適用回数が1以下であることを証明。")
    if intent["at_most_one_effect"] and arch["acknowledgement"] == "before_commit" \
            and arch["recovery"] == "replay" and arch["dedup"] != "atomic_with_stock":
        add("ARCH004", f'{arch["context"]}: recovery=replay, dedup={arch["dedup"]}',
            "Aを受理してジャーナルに記録 → 在庫を減算 → 完了記録の前にクラッシュ → 回復時にAを再実行してもう一度減算。単回配送でも起きる。",
            "再実行前に効果の有無を判定できるよう、業務IDの記録と在庫更新を同一の原子的処理にする。")
    if intent["no_lost_acknowledged"] and arch["acknowledgement"] == "before_commit":
        if arch["recovery"] != "replay":
            add("ARCH002", "ACKがコミットより先で、再実行がない。",
                "成功ACK → コミット前にクラッシュ → 再起動後にも更新が反映されない。",
                "耐久コミット後にACKする。先行ACKが必要なら、ACK前に永続化する受付と回復契約を別途レビュー。")
        if not model["crash_between_ack_and_commit"]:
            add("SPEC002", "ACK直後のクラッシュ窓がモデルの宣言に含まれていない。",
                "ACK → クラッシュ → リカバリの順序を定理が扱わない。",
                "受理・コミット・回復を別遷移にし、受理済みIDの永続化/回復義務を別途検証。")
    if intent["nonnegative_stock"] and arch["execution"] == "concurrent":
        if arch["stock_update"] != "atomic_conditional":
            add("ARCH003", "並行実行なのに在庫更新は分離したread/write。",
                "在庫1をAとBが読む → 両者が予約成功を返す → 割当が在庫を超える。",
                "在庫条件を含めた原子的な更新を使い、同時予約と再試行を結合テスト。")
        if model["execution"] != "concurrent":
            add("SPEC003", "モデルは直列実行を宣言するが運用は並行。",
                "2つの予約の読み取り/更新が交差する履歴は定理の対象外。",
                "競合履歴または原子的境界への線形化を仕様化し、独立に証跡を要求。")
    if max_need := intent["max_stock"]:
        if model["stock_max"] < max_need:
            add("SPEC004", "モデルの最大値が要求より狭い。",
                f"stock={model['stock_max'] + 1} は要求範囲内だがモデル対象外。",
                "モデルの入力範囲を要求と一致させ、最大付近のケースを追加。")
        if arch["native_stock_max"] < max_need:
            add("BOUND001", "C境界でサポートする最大値が要求に届かない。",
                f"stock={arch['native_stock_max'] + 1} は要求範囲内だがC境界の宣言範囲外。",
                "固定幅型とABI契約を見直すか、要求上限を根拠付きで変更する。")
    return seen


def load_project(root, config="specbridge.json"):
    """Parse and validate the manifest, requirements, architecture and rule contracts."""
    manifest = exact(json.loads(read_file(root, config), object_pairs_hook=unique_dict),
                     "schema requirements architecture rules", "manifest")
    if type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise Invalid("expected schema=1")
    if not isinstance(manifest["rules"], list) or not manifest["rules"]:
        raise Invalid("manifest rules must be a non-empty list")
    reqs = set()
    for kind, _, value in scan_markdown(read_file(root, manifest["requirements"])):
        if kind == "requirement":
            if value in reqs:
                raise Invalid(f"duplicate requirement {value}")
            reqs.add(value)
    if not reqs:
        raise Invalid("no requirement IDs declared in Markdown headings")
    archs = {}
    for line, obj in contract_blocks(root, manifest["architecture"]):
        validate_architecture(obj)
        if obj["context"] in archs:
            raise Invalid(f"duplicate architecture context {obj['context']}")
        archs[obj["context"]] = Located(obj, manifest["architecture"], line)
    if not archs:
        raise Invalid("no architecture contracts")
    rules = {}
    for path in manifest["rules"]:
        if not isinstance(path, str):
            raise Invalid("rule files must be paths")
        blocks = contract_blocks(root, path)
        if not blocks:
            raise Invalid(f"{path}: no rule contract")
        for line, obj in blocks:
            validate_rule(root, obj, reqs)
            if obj["id"] in rules:
                raise Invalid(f"duplicate rule ID {obj['id']}")
            if obj["context"] not in archs:
                raise Invalid(f"{obj['id']}: unknown context {obj['context']}")
            rules[obj["id"]] = Located(obj, path, line)
    return Project(manifest, reqs, archs, rules)


def collect(root, config="specbridge.json"):
    project = load_project(root, config)
    coverage, findings = set(), []
    for rule in project.rules.values():
        coverage.update(rule.obj["requirements"])
        findings.extend(analyze(rule.obj, project.archs[rule.obj["context"]].obj, rule.path, rule.line))
    for req in sorted(project.requirements - coverage):
        findings.append(Finding("TRACE001", project.manifest["requirements"], 1, req,
                                "要求IDに対応するルールがない。", "証跡への到達経路がない。",
                                "対象ルールへ要求IDをリンクするか、形式化対象外とする判断を別途レビュー。"))
    return findings
