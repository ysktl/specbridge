package specbridge.adapter

import kyo.{IO, KyoApp}
import specbridge.contract.{Cases, Grid, Report, Status}
import java.io.{ByteArrayOutputStream, IOException}
import java.nio.file.{Files, Path}
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/** Why an implementation's output could not be observed. None of these is a business rejection. */
enum PortFailure:
  case StartFailed(reason: String)
  case TimedOut(seconds: Long)
  case OutputLimitExceeded(bytes: Int)
  case NonZeroExit(code: Int)
  case CleanupFailed

/** Produces one complete protocol v1 output (grid or cases). Never retried: a failed attempt's side effects are unknown. */
trait NativePort:
  def output(): Either[PortFailure, Array[Byte]]

/** Runs one trusted local executable with no shell, no environment and no stdin. */
final class ProcessNative(command: Seq[String], timeoutSeconds: Long = 5, outputLimit: Int = 32768)
    extends NativePort:
  def output(): Either[PortFailure, Array[Byte]] =
    val builder = new ProcessBuilder(command*).redirectError(ProcessBuilder.Redirect.DISCARD)
    builder.environment().clear()
    val child =
      try builder.start()
      catch case e: IOException => return Left(PortFailure.StartFailed(e.getMessage))
    val result =
      try collect(child)
      catch case e: Throwable => { stop(child); throw e }
    if stop(child) then result else Left(PortFailure.CleanupFailed)

  /** True once the child is known to have exited. */
  private def stop(child: Process): Boolean =
    !child.isAlive || { child.destroyForcibly(); child.waitFor(5, TimeUnit.SECONDS) }

  private def collect(child: Process): Either[PortFailure, Array[Byte]] =
    child.getOutputStream.close()
    val out = ByteArrayOutputStream()
    val exceeded = AtomicBoolean(false)
    // Drained while the child runs, so the budget bounds memory and a full pipe cannot pass for a timeout.
    val reader = Thread.ofPlatform().daemon().start { () =>
      val in = child.getInputStream
      val buffer = new Array[Byte](8192)
      try
        var n = in.read(buffer)
        while n >= 0 && !exceeded.get do
          if out.size + n > outputLimit then
            exceeded.set(true)
            child.destroyForcibly()
          else
            out.write(buffer, 0, n)
            n = in.read(buffer)
      catch case _: IOException => () // the stream closes when the child is killed
      finally in.close()
    }
    val finished = child.waitFor(timeoutSeconds, TimeUnit.SECONDS)
    if !finished then child.destroyForcibly()
    reader.join(TimeUnit.SECONDS.toMillis(5))
    if exceeded.get then Left(PortFailure.OutputLimitExceeded(outputLimit))
    else if !finished then Left(PortFailure.TimedOut(timeoutSeconds))
    else if reader.isAlive then Left(PortFailure.CleanupFailed)
    else if child.exitValue != 0 then Left(PortFailure.NonZeroExit(child.exitValue))
    else Right(out.toByteArray)

object Check extends KyoApp:
  /** Reads the oracle before running the port so a broken oracle is reported as Invalid input. */
  def verify(port: NativePort, oracle: Path): Report =
    observe(port, oracle, Grid.keys.length)(Grid.verify)

  /** Explicit inputs: the port runs the executable on a cases file; `expected` holds independent answers. */
  def verifyCases(port: NativePort, expected: Path): Report =
    observe(port, expected, 0)(Cases.verify)

  private def observe(port: NativePort, expected: Path, size: Int)(compare: (Array[Byte], Array[Byte]) => Report)
      : Report =
    val want =
      try Right(Files.readAllBytes(expected))
      catch case e: IOException => Left(e.getMessage)
    want match
      case Left(reason) => Report.invalid(size, s"expectations unreadable: $reason")
      case Right(want) =>
        port.output() match
          case Left(failure) => Report.unverified(size, s"implementation not observed: $failure")
          case Right(got) => compare(want, got)

  def render(report: Report, against: String = "Lean"): Seq[String] =
    val summary = report.status match
      case Status.Match => s"Scala/Kyo adapter: ${report.matched} cases matched $against."
      case status => s"Scala/Kyo adapter: ${status.toString.toLowerCase} (${report.matched}/${report.expected} matched)"
    val shown = report.findings.take(10).map { f =>
      val key = f.key.fold("")((s, r) => s" [$s $r]")
      s"  ${f.status.toString.toLowerCase}$key: ${f.detail}"
    }
    val hidden = report.findings.length - shown.length
    (summary +: shown) ++ Option.when(hidden > 0)(s"  ... $hidden more findings")

  run {
    IO {
      val code = args.toSeq match
        case Seq(native, oracle) =>
          val report = verify(ProcessNative(Seq(Path.of(native).toAbsolutePath.toString)), Path.of(oracle))
          render(report).foreach(println)
          report.status.exitCode
        case Seq("cases", native, input, expected) =>
          val command = Seq(Path.of(native).toAbsolutePath.toString, "cases", Path.of(input).toAbsolutePath.toString)
          val report = verifyCases(ProcessNative(command), Path.of(expected))
          render(report, "the independent expectations").foreach(println)
          report.status.exitCode
        case _ =>
          System.err.println("usage: Check <native-executable> <lean-oracle-output>\n" +
            "       Check cases <native-executable> <cases-input> <expected-answers>")
          Status.Invalid.exitCode
      if code != 0 then sys.exit(code)
    }
  }
