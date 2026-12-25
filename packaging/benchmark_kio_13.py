"""Measure the actual KIO inventory protocol on synthetic local/loopback files.

Cold helper per trial, warm filesystem cache after alternating the order.
RSS is the helper's VmHWM, not the operating system or separate KIO workers.
No personal files, external servers, or thresholds derived from timings.
"""
import argparse
from collections import defaultdict, deque
import json
import os
from pathlib import Path
import queue
import statistics
import subprocess
import threading
import time
from urllib.parse import unquote, urlsplit

STABLE = "30d7c281af45fc3ee82796f77bf6cffe81740fb7"


class Helper:
    def __init__(self, tool):
        self.tool = tool
        self.process = None
        self.messages = queue.Queue()
        self.pending = defaultdict(deque)
        self.id = 0

    def __enter__(self):
        self.process = subprocess.Popen([self.tool, "--serve"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        def read():
            try:
                for line in self.process.stdout:
                    self.messages.put(json.loads(line))
            finally:
                self.messages.put(None)
        threading.Thread(target=read, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def request(self, url, recursive=False):
        self.id += 1
        key = str(self.id)
        self.process.stdin.write((json.dumps({"id": key, "url": url, "watch": False,
                    "recursive": recursive, "showHidden": True}) + "\n").encode())
        self.process.stdin.flush()
        return key

    def event(self, key):
        deadline = time.monotonic() + 120
        while not self.pending[key]:
            event = self.messages.get(timeout=max(0.1, deadline-time.monotonic()))
            if event is None:
                raise RuntimeError("helper exited")
            if time.monotonic() >= deadline:
                raise TimeoutError("inventory did not complete")
            self.pending[event["id"]].append(event)
        return self.pending[key].popleft()

    def rows(self, key):
        while True:
            event = self.event(key)
            kind = event["event"]
            if kind == "done":
                return
            if kind == "error":
                detail = str(event.get("error", "unknown error"))
                secret_file = Path.home() / ".benchmark-password"
                if secret_file.is_file():
                    detail = detail.replace(secret_file.read_text().strip(), "[redacted]")
                raise RuntimeError("inventory reported an error: " + detail)
            if kind == "items":
                yield from event["entries"]

    def peak_kib(self):
        for line in Path(f"/proc/{self.process.pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
        raise RuntimeError("missing RSS measurement")


def inventory(tool, location, expected, panes):
    start = time.perf_counter()
    first = None
    with Helper(tool) as helper:
        keys = [helper.request(location) for _ in range(panes)]
        rows = [set() for _ in keys]
        counts = [0 for _ in keys]
        # Consume events in arrival order for the concurrent case, rather than
        # waiting for all of the first pane while the second pane completes.
        remaining = set(keys)
        while remaining:
            event = helper.messages.get(timeout=120)
            if event is None:
                raise RuntimeError("inventory helper exited")
            key, kind = event["id"], event["event"]
            if key not in remaining:
                continue
            if kind == "error":
                raise RuntimeError("inventory error")
            if kind == "done":
                remaining.remove(key)
            if kind == "items":
                first = first if first is not None else time.perf_counter()-start
                i = keys.index(key)
                counts[i] += len(event["entries"])
                rows[i].update(item["realName"] for item in event["entries"])
        total = time.perf_counter()-start
        assert first is not None and all(row == expected for row in rows) and counts == [len(expected)]*panes, \
            (panes, len(expected), counts, [len(row) for row in rows])
        return {"first_ms": first*1000, "total_ms": total*1000,
                "helper_peak_kib": helper.peak_kib(), "entries": sum(counts)}


def relative_path(root, url):
    root_path = unquote(urlsplit(root).path).rstrip("/") + "/"
    path = unquote(urlsplit(url).path)
    assert path.startswith(root_path), (root_path, path)
    return path[len(root_path):].rstrip("/")


def remote_search(tool, root, expected, native):
    start = time.perf_counter()
    first = None
    found = set()
    seen = 0
    size = 0
    requests = 0
    with Helper(tool) as helper:
        pending = deque([root])
        while pending:
            location = pending.popleft()
            requests += 1
            for item in helper.rows(helper.request(location, recursive=native)):
                if item["directory"]:
                    if not native:
                        pending.append(item["url"])
                    continue
                if first is None:
                    first = time.perf_counter()-start
                path = relative_path(root, item["url"])
                seen += 1
                found.add(path)
                size += int(item["size"])
        elapsed = time.perf_counter()-start
        assert first is not None and found == expected and seen == len(expected), (seen, len(found), len(expected))
        assert size == len(expected)*8, (size, len(expected))
        return {"first_ms": first*1000, "total_ms": elapsed*1000,
                "helper_peak_kib": helper.peak_kib(), "entries": seen,
                "requests": requests, "logical_bytes": size}


def measure_case(name, operations, results):
    samples = defaultdict(list)
    for trial in range(3):
        for version in (("stable", "candidate") if trial % 2 == 0 else ("candidate", "stable")):
            try:
                row = operations[version]()
            except (AssertionError, OSError, RuntimeError, TimeoutError, queue.Empty) as error:
                if version == "candidate":
                    raise
                row = {"error": type(error).__name__, "detail": str(error)}
            print(json.dumps({"case": name, "version": version, "trial": trial+1, **row}), flush=True)
            samples[version].append(row)
    summary = {}
    for version, rows in samples.items():
        valid = [row for row in rows if "error" not in row]
        summary[version] = {
            "successful_trials": len(valid),
            "samples": rows,
            "median": {key: statistics.median(row[key] for row in valid)
                       for key in ("first_ms", "total_ms", "helper_peak_kib")} if valid else {},
        }
    results[name] = summary
    print("BENCHMARK_MEDIANS", json.dumps({"case": name, **{
        version: item["median"] for version, item in summary.items()}}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stable", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--local", required=True, type=Path)
    parser.add_argument("--network", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.local.mkdir()
    args.network.mkdir(exist_ok=True)
    results = {}
    report = {"baseline": STABLE, "candidate": args.candidate_sha,
              "kernel": os.uname().release, "cpu_count": os.cpu_count(),
              "distro": Path("/etc/os-release").read_text(),
              "packages": subprocess.check_output(["rpm", "-q", "kf6-kio", "qt6-qtbase",
                                                   "kio-extras", "samba", "openssh-server"], text=True).splitlines(),
              "results": results}
    def save():
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    tools = {"stable": args.stable, "candidate": args.candidate}
    for size in (1000, 10000, 50000):
        folder = args.local / str(size)
        folder.mkdir()
        expected = {f"média {i:05d}.txt" for i in range(size-1)} | {"dernier "}
        for name in expected:
            (folder / name).touch()
        for panes in (1, 2):
            measure_case(f"local-{size}-{panes}-panes", {
                version: lambda tool=tool: inventory(tool, folder.as_uri(), expected, panes)
                for version, tool in tools.items()}, results)
            save()
    expected = set()
    for subdir in range(16):
        folder = args.network / f"dossier-{subdir:02d}"
        folder.mkdir()
        for index in range(64):
            name = f"média {index:02d}.txt"
            (folder / name).write_bytes(b"12345678")
            expected.add(f"{folder.name}/{name}")
    password = (Path.home() / ".benchmark-password").read_text().strip()
    for protocol, url in (("smb", "smb://127.0.0.1/mirivue"),
                          ("sftp", "sftp://bench:" + password + "@127.0.0.1" + str(args.network))):
        # Direct smoke listing uses the exact same KIO worker and fixture for
        # both versions; it exposes a readable protocol error before timing.
        for version, tool in tools.items():
            with Helper(tool) as helper:
                folders = list(helper.rows(helper.request(url)))
                assert len(folders) == 16, (protocol, version, len(folders))
        measure_case(protocol + "-recursive-1024", {
            version: lambda tool=tool, version=version: remote_search(tool, url, expected, version=="candidate")
            for version, tool in tools.items()}, results)
        save()


if __name__ == "__main__":
    main()
