package specbridge.contract

import java.nio.ByteBuffer
import java.nio.charset.{CharacterCodingException, CodingErrorAction, StandardCharsets}

/** Grid protocol v1: one LF-terminated line `stock request (remaining|reject)` per key, in `keys` order. */
object Grid:
  val StockMax = 16
  val keys: Vector[(Int, Int)] =
    (for stock <- 0 to StockMax; request <- 0 to StockMax yield (stock, request)).toVector

  private val Number = "0|[1-9][0-9]{0,8}"
  private val Line = s"($Number) ($Number) ($Number|reject)".r

  /** Position i answers keys(i). Nothing is defaulted: an unusable line stays a Left with its reason. */
  def decode(bytes: Array[Byte]): Either[String, Vector[Either[String, Outcome]]] =
    for
      text <- utf8(bytes)
      _ <- Either.cond(text.nonEmpty, (), "empty output")
      _ <- Either.cond(text.endsWith("\n"), (), "output does not end with LF")
      _ <- Either.cond(!text.contains('\r'), (), "CR in output; protocol v1 uses LF only")
    yield text.split("\n", -1).toVector.init.zipWithIndex.map { (line, index) =>
      keys.lift(index) match
        case None => Left(s"line ${index + 1}: extra line '$line'")
        case Some(key) => row(line, key).left.map(reason => s"line ${index + 1}: $reason")
    }

  private def row(line: String, key: (Int, Int)): Either[String, Outcome] = line match
    case Line(stock, request, answer) =>
      if (stock.toInt, request.toInt) != key then Left(s"expected key ${key._1} ${key._2}, got '$line'")
      else Right(if answer == "reject" then Outcome.Rejected else Outcome.Accepted(answer.toInt))
    case _ => Left(s"not a v1 row: '$line'")

  private[contract] def utf8(bytes: Array[Byte]): Either[String, String] =
    try
      Right(StandardCharsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
        .decode(ByteBuffer.wrap(bytes)).toString)
    catch case e: CharacterCodingException => Left(s"invalid UTF-8: ${e.getMessage}")

  /** Compares an implementation's output with the oracle. A broken oracle is Invalid, broken output Unverified. */
  def verify(oracle: Array[Byte], actual: Array[Byte]): Report =
    val expected = decode(oracle).flatMap { lines =>
      val problems = lines.collect { case Left(reason) => reason }
      if problems.nonEmpty then Left(problems.head)
      else if lines.length != keys.length then Left(s"${lines.length} of ${keys.length} rows")
      else Right(lines.collect { case Right(outcome) => outcome })
    }
    expected match
      case Left(reason) => Report.invalid(keys.length, s"oracle: $reason")
      case Right(want) =>
        decode(actual) match
          case Left(reason) => Report.unverified(keys.length, s"implementation: $reason")
          case Right(got) => compare(want, got)

  private def compare(want: Vector[Outcome], got: Vector[Either[String, Outcome]]): Report =
    val perKey = keys.zip(want).zipWithIndex.map { case ((key, expected), index) =>
      got.lift(index) match
        case None => Some(Finding(Status.Unverified, Some(key), "missing row"))
        case Some(Left(reason)) => Some(Finding(Status.Unverified, Some(key), reason))
        case Some(Right(actual)) if actual != expected =>
          Some(Finding(Status.Mismatch, Some(key), s"expected $expected, got $actual"))
        case Some(Right(_)) => None
    }
    val extra = got.drop(keys.length).collect { case Left(reason) => Finding(Status.Unverified, None, reason) }
    Report(keys.length, perKey.count(_.isEmpty), perKey.flatten ++ extra)
