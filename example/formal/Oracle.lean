import SpecBridge.Reservation

set_option warningAsError true

/-- Canonical decimal (`0` or no leading zero). Unbounded: the model's input is `Nat`, not `uint32`. -/
def parseNat (token : String) : Option Nat :=
  if token.isEmpty || (token.startsWith "0" && token.length > 1) || !token.all Char.isDigit then none
  else token.toNat?

def answer (stock request : Nat) : String :=
  match SpecBridge.reserve stock request with
  | some remaining => toString remaining
  | none => "reject"

def grid : IO UInt32 := do
  for stock in [:17] do
    for request in [:17] do
      IO.println s!"{stock} {request} {answer stock request}"
  return 0

/-- Cases protocol v1, as in native/reserve.c: `ID STOCK REQUEST` in, `ID (remaining|reject|invalid)` out. -/
def cases (path : System.FilePath) : IO UInt32 := do
  let text ← IO.FS.readFile path
  let lines := text.splitOn "\n"
  if lines.getLast? != some "" then return 2
  for line in lines.dropLast do
    match line.splitOn " " with
    | [id, stock, request] =>
      if id.isEmpty then return 2
      match parseNat stock, parseNat request with
      | some s, some r => IO.println s!"{id} {answer s r}"
      | _, _ => IO.println s!"{id} invalid"
    | _ => return 2
  return 0

def main (args : List String) : IO UInt32 :=
  match args with
  | [] => grid
  | ["cases", path] => cases path
  | _ => return 2

#print axioms SpecBridge.reserve_sound
#print axioms SpecBridge.reserve_complete
