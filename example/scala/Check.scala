//> using scala 3.7.3
//> using dep io.getkyo::kyo-core:0.19.0

import kyo.*
import java.nio.charset.StandardCharsets.UTF_8
import java.nio.file.{Files, Path}
import java.util.concurrent.TimeUnit
import scala.jdk.CollectionConverters.*

/** A test-only adapter for the local, trusted example executable. */
object Check extends KyoApp:
  def verify(native: Path, oracle: Path): Unit =
    val out = Files.createTempFile("specbridge-native-", ".txt")
    try
      val child = new ProcessBuilder(native.toAbsolutePath.toString)
        .redirectOutput(out.toFile)
        .redirectError(ProcessBuilder.Redirect.INHERIT)
        .start()
      try
        child.getOutputStream.close()
        require(child.waitFor(5, TimeUnit.SECONDS), "C process timed out")
        require(child.exitValue() == 0, s"C process exited ${child.exitValue()}")
        require(Files.size(out) <= 32768, "unexpectedly large C output")
        val actual = Files.readAllLines(out, UTF_8).asScala.toVector
        val expected = Files.readAllLines(oracle, UTF_8).asScala.toVector
        val pairs = (for stock <- 0 to 16; request <- 0 to 16 yield s"$stock $request ").toVector
        require(actual.length == pairs.length && expected.length == pairs.length, "incomplete grid")
        actual.zip(expected).zip(pairs).foreach { case ((got, want), prefix) =>
          require(got.startsWith(prefix) && want.startsWith(prefix), s"invalid row at $prefix")
          require(got == want, s"Lean/C differ: expected '$want', got '$got'")
        }
        println(s"Scala/Kyo adapter: ${pairs.length} cases matched Lean.")
      finally
        if child.isAlive then
          child.destroyForcibly()
          child.waitFor(5, TimeUnit.SECONDS)
    finally Files.deleteIfExists(out)

  run {
    IO {
      require(args.length == 2, "usage: Check <native-executable> <lean-oracle-output>")
      verify(Path.of(args(0)), Path.of(args(1)))
    }
  }
