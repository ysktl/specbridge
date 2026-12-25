package specbridge.contract

/** A valid RULE-STOCK-001 answer. A rejection is a business result, not a failure. */
enum Outcome:
  case Accepted(remaining: Int)
  case Rejected

/** Ordered by how strongly it blocks a match: the worst finding decides the report. */
enum Status(val exitCode: Int):
  case Match extends Status(0)
  case Unverified extends Status(3)
  case Mismatch extends Status(1)
  case Invalid extends Status(2)

/** `key` is the (stock, request) pair the finding is about, when there is one. */
final case class Finding(status: Status, key: Option[(Int, Int)], detail: String)

/** Every finding is kept; `status` never hides a mismatch behind an unverified row or vice versa. */
final case class Report(expected: Int, matched: Int, findings: Vector[Finding]):
  def status: Status =
    if findings.isEmpty then
      if expected > 0 && matched == expected then Status.Match else Status.Unverified
    else findings.map(_.status).maxBy(_.ordinal)

object Report:
  def unverified(expected: Int, detail: String): Report =
    Report(expected, 0, Vector(Finding(Status.Unverified, None, detail)))
  def invalid(expected: Int, detail: String): Report =
    Report(expected, 0, Vector(Finding(Status.Invalid, None, detail)))
