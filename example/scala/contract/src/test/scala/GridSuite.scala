package specbridge.contract

import java.nio.charset.StandardCharsets.UTF_8

class GridSuite extends munit.FunSuite:
  // Written from RULE-STOCK-001's text, not from the Lean/C code under test.
  private def answer(stock: Int, request: Int): String =
    if request == 0 || request > stock then "reject" else (stock - request).toString

  private val rows = Grid.keys.map((s, r) => s"$s $r ${answer(s, r)}")
  private def bytes(lines: Seq[String]): Array[Byte] = lines.mkString("", "\n", "\n").getBytes(UTF_8)
  private val oracle = bytes(rows)
  private def check(actual: Array[Byte]): Report = Grid.verify(oracle, actual)
  private def replace(stock: Int, request: Int, line: String): Seq[String] =
    rows.updated(Grid.keys.indexOf((stock, request)), line)

  test("the full grid matches and a valid reject is a business result") {
    val report = check(oracle)
    assertEquals((report.status, report.matched, report.findings), (Status.Match, 289, Vector()))
    assertEquals(Grid.decode(oracle).map(_(1)), Right(Right(Outcome.Rejected)))
  }

  test("a wrong decoded value is a mismatch on that key only") {
    val report = check(bytes(replace(16, 1, "16 1 14")))
    assertEquals(report.status, Status.Mismatch)
    assertEquals(report.findings.map(_.key), Vector(Some((16, 1))))
    assertEquals(report.matched, 288)
  }

  test("unknown words, extra columns and non-canonical numbers are unverified, never reject") {
    for line <- Seq("0 0 refuse", "0 0 reject x", "0 0 -1", "00 0 reject", "0 0 1000000000", "0  0 reject", "0 0") do
      val report = check(bytes(replace(0, 0, line)))
      assertEquals(report.status, Status.Unverified, line)
      assertEquals(report.findings.map(_.key), Vector(Some((0, 0))), line)
  }

  test("missing, duplicated, reordered and extra rows are not a match") {
    val cases = Map(
      "missing" -> rows.init,
      "duplicated" -> (rows.init :+ rows.init.last),
      "reordered" -> (rows.drop(1).take(1) ++ rows.take(1) ++ rows.drop(2)),
      "extra" -> (rows :+ "16 16 0"),
    )
    for (name, lines) <- cases do assertEquals(check(bytes(lines)).status, Status.Unverified, name)
  }

  test("an observed mismatch and an unusable row are both reported; mismatch decides") {
    val lines = replace(16, 1, "16 1 14").updated(0, "0 0 ???")
    val report = check(bytes(lines))
    assertEquals(report.status, Status.Mismatch)
    assertEquals(report.findings.map(_.status).toSet, Set(Status.Mismatch, Status.Unverified))
  }

  test("whole-output defects are unverified") {
    val crlf = rows.mkString("", "\r\n", "\r\n").getBytes(UTF_8)
    for (name, actual) <- Seq("empty" -> Array.emptyByteArray, "no final LF" -> oracle.init,
                              "CRLF" -> crlf, "bad UTF-8" -> (oracle :+ 0xff.toByte)) do
      assertEquals(check(actual).status, Status.Unverified, name)
  }

  test("a broken oracle is invalid input, whatever the implementation says") {
    for broken <- Seq(bytes(rows.init), bytes(replace(0, 0, "0 0 maybe")), Array.emptyByteArray) do
      assertEquals(Grid.verify(broken, oracle).status, Status.Invalid)
  }

  test("the worst finding decides and an empty report is not a match") {
    def f(status: Status) = Finding(status, None, "")
    assertEquals(Report(1, 0, Vector(f(Status.Unverified), f(Status.Invalid), f(Status.Mismatch))).status,
                 Status.Invalid)
    assertEquals(Report(0, 0, Vector()).status, Status.Unverified)
    assertEquals(Report(289, 288, Vector()).status, Status.Unverified)
  }
