# docs/design.md must cover every source file, and give each threshold the value the code has.
import importlib.util
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECTION = re.compile(r"^### `([^`]+)`\n(.*?)(?=^##|\Z)", re.M | re.S)
ROW = re.compile(r"^\| `([^`]+)` \| `([^`]+)` \|", re.M)


def sections() -> dict[str, str]:
    found = SECTION.findall((ROOT / "docs" / "design.md").read_text())
    assert len(found) == len(dict(found)), "a file is described twice"
    return dict(found)


def source_files() -> set[str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard",
                             "conscience", "scripts"],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    # A package's __init__ only holds its table list, except the page's, which writes it.
    return {f for f in listed if not f.endswith("__init__.py") or "visual" in f}


JS_CONST = re.compile(r"^\s*const ([A-Z_]+) = ([\d.]+);", re.M)


def values(path: str) -> dict:
    if path.endswith(".js"):
        return {name: eval(value) for name, value in JS_CONST.findall((ROOT / path).read_text())}
    return vars(load(path))


def load(path: str):
    name = path.removesuffix(".py").replace("/", ".")
    if path.startswith("conscience/"):
        return importlib.import_module(name)
    spec = importlib.util.spec_from_file_location("design_" + name.replace(".", "_"), ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_source_file_is_described():
    assert set(sections()) == source_files()


def test_every_threshold_has_the_value_in_the_code():
    checked = 0
    for path, text in sections().items():
        rows = ROW.findall(text)
        module = values(path) if rows else {}
        for name, value in rows:
            assert eval(name, module) == eval(value), f"{path}: {name}"
            checked += 1
    assert checked >= 60
