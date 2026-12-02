"""Extract the receiver Ez trace from a gprMax .h5 output (stdlib + h5py)."""
import json
import sys

import h5py

h5_path, out_path = sys.argv[1], sys.argv[2]
with h5py.File(h5_path, "r") as fh:
    dt = float(fh.attrs["dt"])
    iterations = int(fh.attrs["Iterations"])
    version = str(fh.attrs["gprMax"])
    title = str(fh.attrs["Title"])
    ez = [float(v) for v in fh["rxs/rx1/Ez"][:]]
if len(ez) != iterations:
    raise ValueError(f"Ez length {len(ez)} != Iterations {iterations}")
record = {
    "schema": "textlayout.gprmax-trace.v1",
    "gprmax_version": version,
    "title": title,
    "dt_s": dt,
    "iterations": iterations,
    "times_ns": [i * dt * 1e9 for i in range(iterations)],
    "ez": ez,
}
with open(out_path, "w", encoding="utf-8") as fp:
    json.dump(record, fp, indent=2)
    fp.write("\n")
