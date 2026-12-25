package specbridge.adapter

import kyo.{IO, KyoApp}
import specbridge.contract.{Grid, Report, Status}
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

/** Produces one complete protocol v1 output. Never retried: a failed attempt's side effects are unknown. */
trait NativePort:
  def grid(): Either[PortFailure, Array[Byte]]

/** Runs one trusted local executable with no shell, no environment and no stdin. */
final class ProcessNative(command: Seq[String], timeoutSeconds: Long = 5, outputLimit: Int = 32768)
    extends NativePort:
  def grid(): Either[PortFailure, Array[Byte]] =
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
    val expected =
      try Right(Files.readAllBytes(oracle))
      catch case e: IOException => Left(e.getMessage)
    expected match
      case Left(reason) => Report.invalid(Grid.keys.length, s"oracle unreadable: $reason")
      case Right(want) =>
        port.grid() match
          case Left(failure) => Report.unverified(Grid.keys.length, s"implementation not observed: $failure")
          case Right(got) => Grid.verify(want, got)

  def render(report: Report): Seq[String] =
    val summary = report.status match
      case Status.Match => s"Scala/Kyo adapter: ${report.matched} cases matched Lean."
      case status => s"Scala/Kyo adapter: ${status.toString.toLowerCase} (${report.matched}/${report.expected} matched)"
    val shown = report.findings.take(10).map { f =>
      val key = f.key.fold("")((s, r) => s" [$s $r]")
      s"  ${f.status.toString.toLowerCase}$key: ${f.detail}"
    }
    val hidden = report.findings.length - shown.length
    (summary +: shown) ++ Option.when(hidden > 0)(s"  ... $hidden more findings")

  run {
    IO {
      val code = if args.length != 2 then
        System.err.println("usage: Check <native-executable> <lean-oracle-output>")
        Status.Invalid.exitCode
      else
        val report = verify(ProcessNative(Seq(Path.of(args(0)).toAbsolutePath.toString)), Path.of(args(1)))
        render(report).foreach(println)
        report.status.exitCode
      if code != 0 then sys.exit(code)
    }
  }
