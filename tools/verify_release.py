"""Offline source review, artifact build and install verification."""
import ast
from base64 import urlsafe_b64encode
import csv
from email.parser import BytesParser
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = frozenset({
    ".github/workflows/ci.yml", ".gitignore", "CHANGELOG.md", "CONTRIBUTING.md", "LICENSE",
    "MANIFEST.in", "README.md", "SECURITY.md", "docs/api.md", "docs/schema-subset.md",
    "docs/security.md", "examples/denied_plan.py", "examples/deterministic_route.py",
    "examples/typed_dependencies.py", "pyproject.toml", "src/plannerkit/__init__.py",
    "src/plannerkit/errors.py", "src/plannerkit/jsonio.py", "src/plannerkit/planner.py",
    "src/plannerkit/registry.py", "src/plannerkit/routing.py", "tests/test_adversarial.py",
    "tests/test_plannerkit.py", "tools/verify_release.py",
})
PACKAGE = {name.removeprefix("src/"): name for name in PUBLIC if name.startswith("src/")}
DIST = "nerv_plannerkit"
VERSION = "0.1.0"
MAINTAINER = "Elanthamizh S"
REPOSITORY = "https://github.com/l91427588-cloud/plannerkit"
ARTIFACT_ID = f"{DIST}-{VERSION}"
DIST_INFO = ARTIFACT_ID + ".dist-info"
APACHE_SHA256 = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
EGG_INFO = f"src/{DIST}.egg-info"
SECRET_MARKERS = (
    r"(?i)\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    r"\b(?:ghp_|github_pat_|sk-live-|AIza)[A-Za-z0-9_-]{25,}\b",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"(?i)[a-z]:[\\/]users[\\/][^\\/\s]+",
    r"(?m)^[ \t]*(?:from|import)[ \t]+app(?:[. \t]|$)",
)
BUILD_CODE = """
import sys
from setuptools import build_meta
kind = sys.argv[1]
print(getattr(build_meta, 'build_' + kind)(sys.argv[2]), flush=True)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(command, cwd, env):
    subprocess.run(command, cwd=cwd, env=env, check=True)


def digest(data):
    return sha256(data).hexdigest()


def source_inventory():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    require(project.get("license") == "Apache-2.0" and project.get("license-files") == ["LICENSE"],
            "Unexpected release license metadata")
    require(project.get("maintainers") == [{"name": MAINTAINER}]
            and project.get("urls", {}).get("Repository") == REPOSITORY, "Unexpected release project identity")
    actual = set()
    for directory, folders, files in os.walk(ROOT):
        if Path(directory) == ROOT:
            folders[:] = [name for name in folders if name not in {".git", "dist", "release-review"}]
            files = [name for name in files if name != ".git"]
        folders[:] = [name for name in folders if name != "__pycache__"]
        for part in [*folders, *files]:
            path = Path(directory) / part
            name = path.relative_to(ROOT).as_posix()
            require(not path.is_symlink() and part != ".git", f"Unexpected link or nested Git metadata: {name}")
            if path.is_file():
                actual.add(name)
    require(actual == PUBLIC,
            f"Source allowlist mismatch, unexpected={sorted(actual - PUBLIC)}, missing={sorted(PUBLIC - actual)}")
    source = {name: (ROOT / name).read_bytes() for name in sorted(PUBLIC)}
    require(digest(source["LICENSE"]) == APACHE_SHA256, "Unexpected Apache-2.0 license text")
    for name, data in source.items():
        text = data.decode("utf-8")
        require(not any(re.search(rule, text) for rule in SECRET_MARKERS), f"Source review marker in {name}")
    return source


def archive_name(name):
    path = PurePosixPath(name)
    require(name and "\\" not in name and not path.is_absolute()
            and not any(part in {".", ".."} or ":" in part for part in name.split("/")),
            "Unsafe archive member")
    return path


def inspect_sdist(path, source):
    generated = {
        "PKG-INFO", "setup.cfg", f"{EGG_INFO}/PKG-INFO", f"{EGG_INFO}/SOURCES.txt",
        f"{EGG_INFO}/top_level.txt", f"{EGG_INFO}/dependency_links.txt",
    }
    files, names = {}, set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            unpacked = archive_name(member.name)
            require(unpacked.parts[0] == ARTIFACT_ID, "Unexpected source archive prefix")
            require(member.name.casefold() not in names, "Duplicate source archive entry")
            names.add(member.name.casefold())
            require(member.isdir() or (member.isfile() and not member.issym()), "Unexpected source archive member type")
            if not member.isdir():
                rel = PurePosixPath(*unpacked.parts[1:]).as_posix()
                require(rel in source or rel in generated, f"Unexpected source archive file: {rel}")
                files[rel] = archive.extractfile(member).read()
        require(source.keys() <= files.keys(), f"Missing source archive files: {sorted(source.keys() - files.keys())}")
        require(all(files[name] == data for name, data in source.items()), "Source archive content differs from review")
        check_metadata(files["PKG-INFO"])
        return files


def inspect_wheel(path, source):
    metadata = {f"{DIST_INFO}/{name}" for name in ("METADATA", "WHEEL", "RECORD", "top_level.txt")}
    license_member = f"{DIST_INFO}/licenses/LICENSE"
    metadata.add(license_member)
    with zipfile.ZipFile(path) as archive:
        files = {}
        for member in archive.infolist():
            archive_name(member.filename)
            require(member.filename not in files and not member.is_dir(), "Unexpected wheel entry")
            require((member.external_attr >> 16) & 0o170000 != 0o120000, "Unexpected wheel link")
            require(member.filename in PACKAGE or member.filename in metadata, f"Unexpected wheel file: {member.filename}")
            files[member.filename] = archive.read(member)
    require(files.keys() == PACKAGE.keys() | metadata, "Incomplete wheel")
    require(all(files[name] == source[original] for name, original in PACKAGE.items()), "Wheel contains changed source")
    check_metadata(files[f"{DIST_INFO}/METADATA"])
    require(files[license_member] == source["LICENSE"], "Wheel license text differs from reviewed source")
    records = {}
    for row in csv.reader(StringIO(files[f"{DIST_INFO}/RECORD"].decode("utf-8"))):
        require(len(row) == 3 and row[0] not in records, "Invalid wheel RECORD row")
        records[row[0]] = tuple(row[1:])
    require(files.keys() == records.keys(), "Wheel RECORD does not cover the expected inventory")
    for name, data in files.items():
        if name.endswith("/RECORD"):
            require(records[name] == ("", ""), "Unexpected wheel RECORD self-hash")
        else:
            encoded = urlsafe_b64encode(sha256(data).digest()).decode().rstrip("=")
            require(records[name] == (f"sha256={encoded}", str(len(data))), "Wheel RECORD mismatch")
    return files


def check_metadata(data):
    metadata = BytesParser().parsebytes(data)
    require(metadata["Name"] == "nerv-plannerkit" and metadata["Version"] == VERSION, "Unexpected artifact identity")
    require(metadata["Requires-Python"] == ">=3.12" and not metadata.get_all("Requires-Dist"), "Unexpected requirements")
    require(metadata["License-Expression"] == "Apache-2.0"
            and metadata.get_all("License-File") == ["LICENSE"], "Unexpected Apache-2.0 metadata")
    require(metadata["Maintainer"] == MAINTAINER
            and f"Repository, {REPOSITORY}" in (metadata.get_all("Project-URL") or []), "Unexpected maintainer or repository")


def prepare_build_tree(folder, files):
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def environment():
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PIP_", "PYTHON", "SETUPTOOLS_", "PLANNERKIT_"))}
    env.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONNOUSERSITE="1",
               PYTHONDONTWRITEBYTECODE="1", PIP_CONFIG_FILE=os.devnull, SOURCE_DATE_EPOCH="1735689600")
    return env


def build_distributions(work, source, build_env):
    input_dir = work / "source"
    built = work / "artifacts"
    built.mkdir(parents=True)
    prepare_build_tree(input_dir, source)
    run([sys.executable, "-B", "-c", BUILD_CODE, "sdist", str(built)], input_dir, build_env)
    sdist = built / f"{ARTIFACT_ID}.tar.gz"
    sdist_files = inspect_sdist(sdist, source)
    unpacked = work / "unpacked-sdist"
    prepare_build_tree(unpacked, sdist_files)
    run([sys.executable, "-B", "-c", BUILD_CODE, "wheel", str(built)], unpacked, build_env)
    wheel = built / f"{ARTIFACT_ID}-py3-none-any.whl"
    return (sdist, sdist_files), (wheel, inspect_wheel(wheel, source))


def verify_runtime_imports(source):
    for name in PACKAGE.values():
        tree = ast.parse(source[name].decode("utf-8"), filename=name, feature_version=(3, 12))
        for node in ast.walk(tree):
            imports = ()
            if isinstance(node, ast.Import):
                imports = tuple(item.name for item in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                imports = (node.module or "",)
            for module in imports:
                require(module.split(".", 1)[0] in sys.stdlib_module_names,
                        f"Non-standard-library import in runtime source {name}")


def main():
    source = source_inventory()
    verify_runtime_imports(source)
    env = environment()
    test_env = dict(env, PYTHONPATH=str(ROOT / "src"))
    run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"], ROOT, test_env)
    build_site = os.environ.get("PLANNERKIT_BUILD_SITE")
    build_env = dict(env, PYTHONPATH=str(Path(build_site).resolve(strict=True))) if build_site else env
    dist = ROOT / "dist"
    require(not dist.is_symlink(), "Artifact directory must not be a link")
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="plannerkit-verify-") as work:
        work = Path(work)
        (sdist, sdist_files), (wheel, wheel_files) = build_distributions(work / "release", source, build_env)
        venv = work / "installed"
        run([sys.executable, "-I", "-B", "-m", "venv", str(venv)], work, env)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run([str(python), "-I", "-B", "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)], work, env)
        run([str(python), "-I", "-B", "-m", "pip", "check"], work, env)
        for example in sorted(name for name in PUBLIC if name.startswith("examples/")):
            run([str(python), "-I", "-B", str(ROOT / example)], work, env)
        manifest = {
            "project": "nerv-plannerkit",
            "version": VERSION,
            "license": "Apache-2.0",
            "maintainer": MAINTAINER,
            "repository": REPOSITORY,
            "python_verified": sys.version.split()[0],
            "source": {name: digest(data) for name, data in source.items()},
            "artifacts": {
                artifact.name: {"sha256": digest(artifact.read_bytes()),
                                "members": {name: digest(data) for name, data in sorted(members.items())}}
                for artifact, members in ((sdist, sdist_files), (wheel, wheel_files))
            },
        }
        for artifact in (sdist, wheel):
            shutil.copyfile(artifact, dist / artifact.name)
        (dist / "PUBLICATION_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("PASS: source reviewed, tests passed, wheel built from verified sdist and installed offline.")
    print("Exact source and artifact inventory: dist/PUBLICATION_MANIFEST.json")


if __name__ == "__main__":
    main()
