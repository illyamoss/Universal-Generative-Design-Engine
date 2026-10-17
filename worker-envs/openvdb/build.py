"""Build thin OpenVDB CSG/distance glue against the locked worker libraries."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent
    prefix = Path(sys.prefix)
    output = prefix / "bin" / "ugde-vdb-rebuild"
    compiler = os.environ.get("CXX", "clang++")
    flags = ["-std=c++17", "-O2"]
    subprocess.run(
        [
            compiler,
            *flags,
            str(root / "rebuild.cpp"),
            "-I" + str(prefix / "include"),
            "-L" + str(prefix / "lib"),
            "-Wl,-rpath," + str(prefix / "lib"),
            "-lopenvdb",
            "-ltbb",
            "-o",
            str(output),
        ],
        check=True,
    )
    manifest = {
        "compiler": subprocess.check_output([compiler, "--version"], text=True).splitlines()[0],
        "flags": flags,
        "openvdb_version": "13.1.0",
        "source_sha256": hashlib.sha256((root / "rebuild.cpp").read_bytes()).hexdigest(),
        "environment_lock_sha256": hashlib.sha256(
            (root / "conda-osx-arm64.lock").read_bytes()
        ).hexdigest(),
    }
    output.with_suffix(".build.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(output)


if __name__ == "__main__":
    main()
