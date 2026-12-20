import Lean

set_option warningAsError true

namespace SpecBridge

/-- RULE-STOCK-001: pure single-reservation rule, not a delivery guarantee. -/
def reserve (stock request : Nat) : Option Nat :=
  if 0 < request ∧ request ≤ stock ∧ stock ≤ 16 then
    some (stock - request)
  else none

theorem reserve_sound (stock request remaining : Nat)
    (h : reserve stock request = some remaining) :
    0 < request ∧ request ≤ stock ∧ stock ≤ 16 ∧ remaining + request = stock := by
  unfold reserve at h
  split at h
  · rename_i guard
    simp only [Option.some.injEq] at h
    obtain ⟨hpos, hle, hmax⟩ := guard
    exact ⟨hpos, hle, hmax, by omega⟩
  · contradiction

theorem reserve_complete (stock request : Nat)
    (h : 0 < request ∧ request ≤ stock ∧ stock ≤ 16) :
    reserve stock request = some (stock - request) := by
  simp [reserve, h]

end SpecBridge
