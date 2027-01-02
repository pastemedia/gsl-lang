"""Benchmark fresh Rust CLI processes and check repeatability on the same machine."""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def measure(binary, sample, command, runs, directory):
    source = Path("examples/adaptive") / f"{sample}.gsl"
    args = [binary, command, source]
    out = directory / "book.pdf"
    if command == "pdf":
        args.extend(["--out", out])
    elapsed = []
    hashes = set()
    for i in range(runs + 1):
        out.unlink(missing_ok=True)
        start = time.perf_counter_ns()
        result = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE, check=True)
        duration = (time.perf_counter_ns() - start) / 1e6
        if i:
            elapsed.append(duration)
        data = out.read_bytes() if command == "pdf" else result.stdout
        if not data:
            raise RuntimeError(f"Empty {command} output for {sample}")
        hashes.add(hashlib.sha256(data).hexdigest())
    return dict(sample=sample, command=command, median_ms=round(statistics.median(elapsed), 3),
                bytes=len(data), repeatable=len(hashes) == 1, sha256=sorted(hashes))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "rust-core/target/release/gsl-cli")
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    binary = args.binary.resolve(strict=True)
    version = subprocess.check_output([binary, "--help"], text=True).splitlines()[0]
    with tempfile.TemporaryDirectory() as tmp:
        results = [measure(binary, name, cmd, args.runs, Path(tmp))
                   for name in ("reader", "reference", "table") for cmd in ("gir", "svg", "pdf")]
    print(json.dumps(dict(version=version, platform=platform.platform(), runs=args.runs,
                          results=results), indent=2))
    return int(any(not item["repeatable"] for item in results))


if __name__ == "__main__":
    raise SystemExit(main())
