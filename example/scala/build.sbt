import sbt.internal.inc.Analysis

scalaVersion := "3.7.3"
libraryDependencies += "io.getkyo" %% "kyo-core" % "0.19.0"
Compile / unmanagedSources := (baseDirectory.value * "*.scala").get()

lazy val specbridgeDeps = taskKey[File]("Export Zinc source dependencies in Make depfile format")

specbridgeDeps := Def.uncached {
  val relations = (Compile / compile).value.asInstanceOf[Analysis].relations
  val converter = fileConverter.value
  val root = baseDirectory.value.toPath.getParent
  def escape(path: String): String =
    path.flatMap {
      case '$' => "$$"
      case c @ (' ' | '#' | '\\') => "\\" + c
      case c => c.toString
    }
  def sourcePath(source: xsbti.VirtualFileRef): String = {
    val path = converter.toPath(source).toAbsolutePath.normalize
    escape(if (path.startsWith(root)) root.relativize(path).toString else path.toString)
  }
  val rules = relations.allSources.toVector.map { source =>
    val dependencies = relations.classNames(source)
      .flatMap(relations.internalClassDeps)
      .flatMap(relations.definesClass) - source
    ("scala-classes:" +: (sourcePath(source) +: dependencies.toVector.map(sourcePath).sorted)).mkString(" ")
  }.sorted
  val depfile = baseDirectory.value / "target" / "specbridge.d"
  IO.write(depfile, rules.mkString("", "\n", "\n"))
  depfile
}
