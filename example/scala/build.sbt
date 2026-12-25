import sbt.internal.inc.Analysis

ThisBuild / scalaVersion := "3.7.3"
// project.scala in each module holds the same pins for Scala CLI; sbt reads src/ only.
ThisBuild / sourcesInBase := false

val munit = "org.scalameta" %% "munit" % "1.3.6" % Test

// Pure protocol, result types and grid verification: Scala/JDK only in production.
lazy val contract = project
  .settings(libraryDependencies += munit)

// Process I/O, timeouts and the Kyo entry point. The only allowed edge is adapter -> contract.
lazy val adapter = project
  .dependsOn(contract)
  .settings(libraryDependencies ++= Seq("io.getkyo" %% "kyo-core" % "0.19.0", munit))

lazy val root = (project in file("."))
  .aggregate(contract, adapter)
  .settings(specbridgeDeps := Def.uncached {
    val analyses = Seq((contract / Compile / compile).value, (adapter / Compile / compile).value)
      .map(_.asInstanceOf[Analysis].relations)
    writeDepfile(analyses, fileConverter.value, baseDirectory.value)
  })

lazy val specbridgeDeps = taskKey[File]("Export Zinc source dependencies of all subprojects in Make depfile format")

// One rule per source. Edges inside a subproject come from Zinc's internal class dependencies;
// edges into another subproject come from its external class dependencies, resolved to the
// defining source through the analysis that produced the class. Library classes are not edges.
def writeDepfile(analyses: Seq[sbt.internal.inc.Relations], converter: xsbti.FileConverter, base: File): File = {
  val root = base.toPath.getParent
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
  // External dependencies are binary names (`Grid$`); map them back to the source class first.
  def definedBy(binaryName: String): Set[xsbti.VirtualFileRef] =
    analyses.flatMap(r => r.productClassName.reverse(binaryName).flatMap(r.definesClass)).toSet
  val rules = analyses.flatMap { relations =>
    relations.allSources.toVector.map { source =>
      val classes = relations.classNames(source)
      val dependencies =
        (classes.flatMap(relations.internalClassDeps).flatMap(relations.definesClass) ++
          classes.flatMap(relations.externalDeps).flatMap(definedBy)) - source
      ("scala-classes:" +: (sourcePath(source) +: dependencies.toVector.map(sourcePath).sorted)).mkString(" ")
    }
  }.sorted
  val depfile = base / "target" / "specbridge.d"
  IO.write(depfile, rules.mkString("", "\n", "\n"))
  depfile
}
