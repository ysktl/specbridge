package specbridge.contract

import java.nio.charset.StandardCharsets.UTF_8

class CasesSuite extends munit.FunSuite:
  private def bytes(lines: Seq[String]): Array[Byte] = lines.mkString("", "\n", "\n").getBytes(UTF_8)
  private val want = Seq("B01 reject", "B02 0", "B03 invalid")
  private def check(lines: Seq[String]): Report = Cases.verify(bytes(want), bytes(lines))

  test("identical answers match, and invalid input is an answer of its own") {
    val report = check(want)
    assertEquals((report.status, report.matched), (Status.Match, 3))
  }

  test("a different answer is a mismatch, invalid and reject are not interchangeable") {
    for (line, index) <- Seq(("B02 1", 1), ("B03 reject", 2), ("B01 invalid", 0)) do
      val report = check(want.updated(index, line))
      assertEquals((report.status, report.matched), (Status.Mismatch, 2), line)
  }

  test("unknown words, extra columns, wrong IDs, missing and extra lines are unverified") {
    for lines <- Seq(want.updated(0, "B01 refuse"), want.updated(0, "B01 reject x"), want.updated(0, "B9 reject"),
                     want.init, want :+ "B04 reject", want.updated(1, "B02 00")) do
      assertEquals(check(lines).status, Status.Unverified, lines.toString)
    assertEquals(Cases.verify(bytes(want), Array.emptyByteArray).status, Status.Unverified)
  }

  test("broken expectations are invalid input") {
    for expected <- Seq(Seq("B01 reject", "B01 0"), Seq("B01 nope")) do
      assertEquals(Cases.verify(bytes(expected), bytes(want)).status, Status.Invalid, expected.toString)
  }
