# The layers of docs/architecture.md: each module imports only from layers
# below it, and, in the foundation, from its own layer. Readers never import each other.
# Every import is counted, including those inside functions and under
# TYPE_CHECKING.
#
# ALLOWED lists the exceptions, each with its reason. An entry that's no longer
# needed fails the test too, so the list only ever shrinks with the code.

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"

FOUNDATION, READERS, MODEL, ACTIONS, FRONT_ENDS = range(5)
NAMES = ["foundation", "readers", "model", "actions", "front ends"]

LAYERS = {
    FOUNDATION: {"core", "text", "config", "settings", "accent", "preferences", "folders",
                 "folder_log", "log_files", "objc"},
    READERS: {"logs", "launchd", "marker", "script", "active", "albums",
               "place_icons", "proposals"},
    MODEL: {"status", "history"},
    ACTIONS: {"controls", "service"},
    # setup sits with install_app, whose script install it took over (Phase 14).
    FRONT_ENDS: {"gui", "__main__", "install_app", "build_app", "build_dmg", "self_test",
                 "setup", ""},
}
# Packages: every module inside takes the package's layer.
PACKAGES = {"gui": FRONT_ENDS}

# (importer, imported): why it's allowed.
ALLOWED: dict[tuple[str, str], str] = {}


def module_name(path: Path) -> str:
    parts = path.relative_to(SRC / "pbm").with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def layer_of(name: str) -> tuple[int, str]:
    # (layer, the unit that counts as one module: a top-level module or package)
    top = name.split(".")[0]
    if top in PACKAGES:
        return PACKAGES[top], top
    for layer, members in LAYERS.items():
        if top in members:
            return layer, top
    raise AssertionError(f"pbm.{name} isn't in any layer: add it to LAYERS")


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "pbm":
            if node.module == "pbm":
                found |= {a.name for a in node.names}
            else:
                found.add(node.module.removeprefix("pbm."))
        elif isinstance(node, ast.Import):
            found |= {a.name.removeprefix("pbm.") for a in node.names
                      if a.name.split(".")[0] == "pbm"}
    return found


def edges() -> set[tuple[str, str]]:
    found = set()
    for path in (SRC / "pbm").rglob("*.py"):
        _, unit = layer_of(module_name(path))
        for target in imports(path):
            _, other = layer_of(target)
            if other != unit:
                found.add((unit, other))
    return found


def problem(edge: tuple[str, str]) -> str | None:
    (a, b) = edge
    la, lb = layer_of(a)[0], layer_of(b)[0]
    if la < lb:
        return f"{a} ({NAMES[la]}) imports {b} ({NAMES[lb]}): upward"
    if la == lb and la in (READERS, MODEL, ACTIONS):
        return f"{a} imports {b}: sideways, both {NAMES[la]}"
    return None


def test_every_module_is_in_a_layer():
    for path in (SRC / "pbm").rglob("*.py"):
        layer_of(module_name(path))


def test_every_import_follows_the_layers():
    found = edges()
    wrong = sorted(p for e in found if (p := problem(e)) and e not in ALLOWED)
    assert wrong == [], "\n".join(wrong)


def test_every_allowed_exception_is_still_needed():
    stale = sorted(e for e in ALLOWED if e not in edges() or problem(e) is None)
    assert stale == [], f"remove these from ALLOWED: {stale}"
