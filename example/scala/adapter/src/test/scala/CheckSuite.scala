package specbridge.adapter

import specbridge.contract.{Grid, Status}
import java.nio.charset.StandardCharsets.UTF_8
import java.nio.file.{Files, Path}

class CheckSuite extends munit.FunSuite:
  private val rows = Grid.keys.map((s, r) => s"$s $r ${if r == 0 || r > s then "reject" else s - r}")
  private val grid = rows.mkString("", "\n", "\n").getBytes(UTF_8)
  private val oracle = FunFixture[Path](
    _ => Files.write(Files.createTempFile("specbridge-oracle-", ".txt"), grid),
    Files.deleteIfExists(_))

  private def port(result: Either[PortFailure, Array[Byte]]): NativePort = () => result
  private val shell = Path.of("/bin/sh")
  private def sh(script: String) = ProcessNative(Seq(shell.toString, "-c", script), timeoutSeconds = 2)

  oracle.test("an observed full grid matches") { path =>
    assertEquals(Check.verify(port(Right(grid)), path).status, Status.Match)
  }

  oracle.test("no port failure is reported as a match or a mismatch") { path =>
    for failure <- Seq(PortFailure.StartFailed("missing"), PortFailure.TimedOut(5),
                       PortFailure.OutputLimitExceeded(1), PortFailure.NonZeroExit(1), PortFailure.CleanupFailed) do
      val report = Check.verify(port(Left(failure)), path)
      assertEquals((report.status, report.matched), (Status.Unverified, 0), failure.toString)
  }

  test("explicit cases are compared with independent answers through the same typed port") {
    val expected = Files.write(Files.createTempFile("specbridge-expected-", ".txt"), "B01 reject\nB02 0\n".getBytes(UTF_8))
    try
      assertEquals(Check.verifyCases(port(Right("B01 reject\nB02 0\n".getBytes(UTF_8))), expected).status, Status.Match)
      assertEquals(Check.verifyCases(port(Right("B01 reject\nB02 1\n".getBytes(UTF_8))), expected).status,
        Status.Mismatch)
      assertEquals(Check.verifyCases(port(Left(PortFailure.NonZeroExit(2))), expected).status, Status.Unverified)
    finally Files.delete(expected)
  }

  test("an unreadable oracle is invalid input and the port is not run") {
    var ran = false
    val report = Check.verify(() => { ran = true; Right(grid) }, Path.of("/nonexistent/specbridge-oracle"))
    assertEquals((report.status, ran), (Status.Invalid, false))
  }

  test("a real child: exit code, timeout, output budget and start failure are typed") {
    assume(Files.isExecutable(shell), "needs /bin/sh")
    assertEquals(sh("printf 'ok\\n'").output().map(String(_, UTF_8)), Right("ok\n"))
    assertEquals(sh("exit 7").output(), Left(PortFailure.NonZeroExit(7)))
    assertEquals(sh("sleep 30").output(), Left(PortFailure.TimedOut(2)))
    assertEquals(sh("exec yes").output(), Left(PortFailure.OutputLimitExceeded(32768)))
    assert(ProcessNative(Seq("/nonexistent/specbridge-native")).output().left.exists {
      case PortFailure.StartFailed(_) => true
      case _ => false
    })
  }

  test("the child gets no environment") {
    assume(Files.isExecutable(shell), "needs /bin/sh")
    assertEquals(sh("printf '%s' \"${HOME-unset}\"").output().map(String(_, UTF_8)), Right("unset"))
  }
