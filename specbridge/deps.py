"""Build a dependency graph from compiler depfiles and find edges missing from the registered one."""
from itertools import chain
from pathlib import Path
import subprocess

from .core import Invalid, checked_path, read_file
from .impact import load_graph, normalized


def tokens(text):
    """Split Make depfile text (gcc/clang -MD) into words, keeping ':' as its own token."""
    text = text.replace("\\\r\n", " ").replace("\\\n", " ")
    words, word, i = [], "", 0
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text) and text[i + 1] in " #\\":
            word += text[i + 1]
            i += 2
            continue
        if char == "$" and text[i + 1:i + 2] == "$":
            word, i = word + "$", i + 2
            continue
        if char in " \t\n" or (char == ":" and (i + 1 == len(text) or text[i + 1] in " \t\n")):
            if word:
                words.append(word)
            if char != " " and char != "\t":
                words.append(char)
            word, i = "", i + 1
            continue
        word, i = word + char, i + 1
    if word:
        words.append(word)
    return words


def rules(text):
    """Yield the prerequisite list of each rule; the first one is the compiled source."""
    line = []
    for word in tokens(text) + ["\n"]:
        if word != "\n":
            line.append(word)
            continue
        if line:
            if line.count(":") != 1 or line[0] == ":":
                raise Invalid(f"depfile: expected 'targets: prerequisites', got {' '.join(line)[:80]}")
            prereqs = line[line.index(":") + 1:]
            if prereqs:  # -MP adds phony 'header.h:' rules without prerequisites
                yield prereqs
        line = []


def project_path(root, name):
    """Return a root-relative path, or None for files the project does not own (system headers)."""
    path = Path(name)
    if path.is_absolute():
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            return None
        return resolved.relative_to(root).as_posix()
    if ".." in path.parts:
        resolved = (root / path).resolve()
        return resolved.relative_to(root).as_posix() if resolved.is_relative_to(root) else None
    return normalized(path.as_posix())


def make_inputs(root, depfiles):
    for depfile in depfiles:
        for source, *inputs in rules(read_file(root, depfile)):
            yield depfile, source, inputs


def lean_inputs(root, sources, lake_dir):
    directory = (root / lake_dir).resolve()
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise Invalid("Lake directory must be inside the project")
    tools = ("lake", "env", "lean", "--src-deps")
    for source in sources:
        path = checked_path(root, source)
        if path.suffix != ".lean":
            raise Invalid(f"{source}: expected a Lean source file")
        try:
            result = subprocess.run([*tools, str(path)], cwd=directory, text=True,
                                    capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise Invalid(f"{source}: Lake dependency query timed out") from exc
        if result.returncode:
            raise Invalid(f"{source}: Lake dependency query failed: {result.stderr or result.stdout}")
        imports = [(directory / line).resolve() for line in result.stdout.splitlines() if line]
        yield source, source, [str(path) for path in imports if not path.is_relative_to(directory / ".lake" / "packages")]


def build_graph(root, depfiles, revision, *, lake_dir=None):
    if not revision:
        raise Invalid("revision is required")
    graph, external = {}, set()
    records = make_inputs(root, depfiles)
    if lake_dir is not None:
        sources = [path for path in depfiles if Path(path).suffix == ".lean"]
        if not sources:
            raise Invalid("--lake requires at least one Lean source")
        records = chain(make_inputs(root, (path for path in depfiles if path not in sources)),
                        lean_inputs(root, sources, lake_dir))
    for origin, source, inputs in records:
        source_path = project_path(root, source)
        if source_path is None:
            raise Invalid(f"{origin}: compiled source outside project: {source}")
        checked_path(root, source_path)
        edges = graph.setdefault(source_path, set())
        for name in inputs:
            path = project_path(root, name)
            if path is None:
                external.add(name)
            elif path != source_path:
                checked_path(root, path)
                edges.add(path)
    if not graph:
        raise Invalid("dependency inputs contain no sources")
    return {"schema": 1, "revision": revision,
            "dependencies": {source: sorted(edges) for source, edges in sorted(graph.items())}}, len(external)


def check(root, depfiles, revision, registered, *, lake_dir=None):
    """Compare observed edges with the registered graph, for the sources the depfiles cover."""
    observed, external = build_graph(root, depfiles, revision, lake_dir=lake_dir)
    known = load_graph(root, registered, revision)
    missing, unobserved = [], []
    for source, edges in observed["dependencies"].items():
        listed = known.get(source, set())
        missing += [{"source": source, "dependency": d} for d in edges if d not in listed]
        unobserved += [{"source": source, "dependency": d} for d in sorted(listed - set(edges))]
    return {"schema": 1, "check": "dependencies", "revision": revision,
            "status": "missing" if missing else "match", "sources": sorted(observed["dependencies"]),
            "missing": missing, "unobserved": unobserved, "external": external}
