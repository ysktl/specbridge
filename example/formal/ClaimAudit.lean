import Lean

set_option warningAsError true

open Lean Meta

/-! Observes what the built modules actually state, so a claim is compared against Lean's
elaborated declarations rather than against theorem names. Usage: `lake exe claimaudit MOD...`.
Prints one JSON object (schema `specbridge.lean-observation/1`) on stdout. -/

/-- Each declaration printed twice: a readable form for reviewers and `pp.all` for comparison. -/
def render (e : Expr) : MetaM (String × String) := do
  let readable := toString (← ppExpr e)
  let exact ← withOptions (fun o => o.setBool `pp.all true) do
    return (← ppExpr e).pretty 1000000
  return (readable, exact)

def kindOf : ConstantInfo → String
  | .thmInfo _ => "theorem"
  | .defnInfo _ => "def"
  | .axiomInfo _ => "axiom"
  | .opaqueInfo _ => "opaque"
  | .inductInfo _ => "inductive"
  | .ctorInfo _ => "constructor"
  | .recInfo _ => "recursor"
  | .quotInfo _ => "quot"

/-- Constants of `pkg` reachable from `start` through types and values, staying inside `pkg`. -/
partial def reaches (env : Environment) (pkg : NameSet) (start : Name) : Array Name := Id.run do
  let mut seen : NameSet := {}
  let mut todo := #[start]
  while h : 0 < todo.size do
    let n := todo.back
    todo := todo.pop
    let some info := env.find? n | continue
    let used := info.type.getUsedConstants ++ (info.value?.map Expr.getUsedConstants).getD #[]
    for u in used do
      if pkg.contains u && !seen.contains u then
        seen := seen.insert u
        todo := todo.push u
  return seen.toArray.qsort Name.lt

def observe (modules : Array Name) : MetaM Json := do
  let env ← getEnv
  let mut pkg : NameSet := {}
  let mut owners : Array (Name × Name) := #[]
  for m in modules do
    let some idx := env.getModuleIdx? m | throwError "module not imported: {m}"
    for n in env.header.moduleData[idx.toNat]!.constNames do
      pkg := pkg.insert n
      owners := owners.push (n, m)
  let mut out := #[]
  for (n, m) in owners.qsort (fun a b => a.1.lt b.1) do
    if n.isInternalDetail then continue
    let some info := env.find? n | continue
    let (type, typeExact) ← render info.type
    let mut fields : List (String × Json) := [
      ("name", toJson n.toString), ("kind", toJson (kindOf info)), ("module", toJson m.toString),
      ("type", toJson type), ("type_exact", toJson typeExact),
      ("axioms", toJson ((← collectAxioms n).map Name.toString |>.qsort (· < ·))),
      -- What the statement itself is about, as opposed to what its proof happens to use.
      ("mentions", toJson ((info.type.getUsedConstants.filter pkg.contains).map Name.toString |>.qsort (· < ·))),
      ("reaches", toJson ((reaches env pkg n).map Name.toString))]
    -- Theorem proofs are irrelevant to the claim; definition bodies are what the theorems describe.
    if let .defnInfo d := info then
      let (value, valueExact) ← render d.value
      fields := fields ++ [("value", toJson value), ("value_exact", toJson valueExact)]
    out := out.push (Json.mkObj fields)
  return Json.mkObj [
    ("schema", "specbridge.lean-observation/1"), ("lean_version", toJson Lean.versionString),
    ("modules", toJson (modules.map Name.toString)), ("constants", Json.arr out)]

unsafe def main (args : List String) : IO UInt32 := do
  if args.isEmpty then
    IO.eprintln "usage: claimaudit MODULE..."
    return 2
  let modules := args.toArray.map String.toName
  initSearchPath (← findSysroot)
  -- Notation unexpanders are compiled code; only trusted local modules are imported here.
  enableInitializersExecution
  let env ← importModules (modules.map ({ module := · })) {} (loadExts := true)
  let ctx : Core.Context := { fileName := "<claimaudit>", fileMap := default, maxHeartbeats := 0 }
  let (json, _) ← (observe modules).toIO ctx { env }
  IO.println json.compress
  return 0
