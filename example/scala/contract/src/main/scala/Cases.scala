package specbridge.contract

/** Cases protocol v1 output: one LF-terminated `ID (remaining|reject|invalid)` line per input, in input order.
 *  `invalid` says the inputs were not uint32 values; it is neither a rejection nor a harness failure. */
object Cases:
  private val Line = "([A-Za-z0-9_-]{1,32}) (0|[1-9][0-9]{0,9}|reject|invalid)".r

  /** Answers in order, each line kept apart: an unusable line stays a Left with its reason. */
  def decode(bytes: Array[Byte]): Either[String, Vector[Either[String, (String, String)]]] =
    for
      text <- Grid.utf8(bytes)
      _ <- Either.cond(text.nonEmpty, (), "empty output")
      _ <- Either.cond(text.endsWith("\n"), (), "output does not end with LF")
    yield text.split("\n", -1).toVector.init.zipWithIndex.map { (line, index) =>
      line match
        case Line(id, answer) => Right((id, answer))
        case _ => Left(s"line ${index + 1}: not a v1 answer '$line'")
    }

  /** Compares answers by case ID and position. Broken expectations are Invalid, broken output Unverified. */
  def verify(expected: Array[Byte], actual: Array[Byte]): Report =
    val want = decode(expected).flatMap { lines =>
      lines.collectFirst { case Left(reason) => reason }.toLeft(lines.collect { case Right(row) => row })
        .flatMap(rows => Either.cond(rows.map(_._1).distinct.length == rows.length && rows.nonEmpty, rows,
          "duplicate or no case IDs"))
    }
    want match
      case Left(reason) => Report.invalid(0, s"expectations: $reason")
      case Right(want) =>
        decode(actual) match
          case Left(reason) => Report.unverified(want.length, s"implementation: $reason")
          case Right(got) => compare(want, got)

  private def compare(want: Vector[(String, String)], got: Vector[Either[String, (String, String)]]): Report =
    val perCase = want.zipWithIndex.map { case ((id, expected), index) =>
      got.lift(index) match
        case None => Some(Finding(Status.Unverified, None, s"$id: missing answer"))
        case Some(Left(reason)) => Some(Finding(Status.Unverified, None, s"$id: $reason"))
        case Some(Right((gotId, _))) if gotId != id =>
          Some(Finding(Status.Unverified, None, s"$id: answer is for '$gotId'"))
        case Some(Right((_, answer))) if answer != expected =>
          Some(Finding(Status.Mismatch, None, s"$id: expected $expected, got $answer"))
        case Some(Right(_)) => None
    }
    val extra = got.drop(want.length).map(_ => Finding(Status.Unverified, None, "extra answer"))
    Report(want.length, perCase.count(_.isEmpty), perCase.flatten ++ extra)
