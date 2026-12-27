#!/usr/bin/env python3
"""Run fault-injection regression: each BUG_* define must cause test failure."""

import argparse, os, re, subprocess, sys, shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "sim" / "build_verilator.sh"
SIM_OBJ = ROOT / "sim" / "obj"

BUGS = [
    "BUG_CRC_INIT",
    "BUG_PAD_OFFBY1",
    "BUG_IFG_SHORT",
    "BUG_FCS_FLIP",
    "BUG_DA_FILTER",
]

# test that is likely to catch each bug (run a couple to be safe)
TESTS = ["eth_tx_rand_test", "eth_rx_rand_test", "eth_full_test"]

RE_UVM_ERR = re.compile(r'UVM_(ERROR|FATAL)\s*:\s*[1-9]')


def build_with_bug(bug, obj_dir):
    """Build the testbench with a single BUG_* define. Returns True on success."""
    env = os.environ.copy()
    env.setdefault("UVM_SRC", "")
    if not env["UVM_SRC"]:
        sys.exit("set UVM_SRC to the Accellera uvm-core/src directory")

    # rebuild into a per-bug obj dir to avoid conflicts
    rtl = ROOT / "rtl"
    tb = ROOT / "tb"
    uvm = env["UVM_SRC"]

    cmd = [
        "verilator", "--binary", "--timing", "--assert", "--timescale", "1ns/1ps",
        "-Wno-fatal", "-Wno-lint", "-Wno-style",
        "-CFLAGS", "-std=c++20 -fcoroutines",
        f"+define+UVM_NO_DPI", f"+define+{bug}",
        f"+incdir+{uvm}", f"+incdir+{tb}",
        "--top-module", "tb_top", "--Mdir", str(obj_dir), "-o", "sim",
        f"{uvm}/uvm_pkg.sv",
        str(rtl / "crc32.sv"),
        str(rtl / "rmii_tx.sv"),
        str(rtl / "tx_ctrl.sv"),
        str(rtl / "rmii_rx.sv"),
        str(rtl / "rx_ctrl.sv"),
        str(rtl / "eth_regs.sv"),
        str(rtl / "eth_mac_top.sv"),
        str(tb / "eth_ifs.sv"),
        str(tb / "eth_pkg.sv"),
        str(tb / "tb_top.sv"),
    ]

    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return r.returncode == 0


def run_test(sim, test, seed=1):
    """Run one test, return True if it FAILED (what we want for bug injection)."""
    r = subprocess.run(
        [str(sim), f"+UVM_TESTNAME={test}", f"+verilator+seed+{seed}"],
        capture_output=True, text=True, timeout=120,
    )
    if r.returncode != 0:
        return True
    if RE_UVM_ERR.search(r.stdout) or RE_UVM_ERR.search(r.stderr):
        return True
    return False


def check_bug(bug):
    """Build with bug, run tests, return (bug, caught, detail)."""
    obj_dir = ROOT / "sim" / f"obj_{bug.lower()}"
    if obj_dir.exists():
        shutil.rmtree(obj_dir)
    obj_dir.mkdir(parents=True)

    if not build_with_bug(bug, obj_dir):
        return (bug, False, "build failed")

    sim = obj_dir / "sim"
    for test in TESTS:
        if run_test(sim, test):
            shutil.rmtree(obj_dir)
            return (bug, True, f"caught by {test}")

    shutil.rmtree(obj_dir)
    return (bug, False, "all tests passed (bug NOT caught)")


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("-j", type=int, default=1, help="parallel bug builds")
    a = a.parse_args()

    print(f"fault injection: {len(BUGS)} bugs x {len(TESTS)} tests\n")

    results = []
    with ThreadPoolExecutor(max_workers=a.j) as ex:
        futs = {ex.submit(check_bug, b): b for b in BUGS}
        for f in as_completed(futs):
            bug, caught, detail = f.result()
            tag = "CAUGHT" if caught else "MISSED"
            print(f"  {bug:<20s} {tag}  ({detail})")
            results.append((bug, caught))

    missed = [b for b, c in results if not c]
    print(f"\n=== {len(results) - len(missed)}/{len(results)} bugs caught ===")
    if missed:
        print(f"MISSED: {', '.join(missed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
