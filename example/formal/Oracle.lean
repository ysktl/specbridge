import SpecBridge.Reservation

set_option warningAsError true

def main : IO Unit := do
  for stock in [:17] do
    for request in [:17] do
      let value := match SpecBridge.reserve stock request with
        | some remaining => toString remaining
        | none => "reject"
      IO.println s!"{stock} {request} {value}"

#print axioms SpecBridge.reserve_sound
#print axioms SpecBridge.reserve_complete
