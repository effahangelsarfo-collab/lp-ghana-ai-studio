"""Deterministically rebuild a onefile exe from a verified PKG + bootloader.

PyInstaller's splice step occasionally corrupts the first ~756 KB of the CArchive
when writing a very large (~500 MB) exe.  The intended exe layout is simply:

    [bootloader bytes][PKG archive bytes]

This script takes the bootloader prefix from an existing exe and concatenates it
with a freshly built, independently verified PKG, then verifies that EVERY
CArchive entry in the result decompresses correctly.

Usage: python scripts/reconstruct_exe.py <bootloader_exe> <source_pkg> <output_exe>
"""
import sys, os, zlib
from PyInstaller.archive.readers import CArchiveReader


def verify(path, verbose=True):
    r = CArchiveReader(path)
    toc = r.toc
    names = list(toc.keys())
    fails = []
    for name in names:
        try:
            data = r.extract(name)
            if data is None:
                fails.append((name, "None"))
        except Exception as e:
            fails.append((name, f"{type(e).__name__}: {e}"))
    if verbose:
        print(f"  entries: {len(names)}  ok: {len(names)-len(fails)}  fails: {len(fails)}")
        for n, e in fails[:25]:
            print("    FAIL:", n, "->", e)
    return len(fails) == 0, fails


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    bootloader_exe, src_pkg, out_exe = sys.argv[1:4]

    # Bootloader prefix = everything before the CArchive in the old exe.
    old = CArchiveReader(bootloader_exe)
    prefix_len = old._start_offset
    print(f"bootloader prefix length: {prefix_len} (from {bootloader_exe})")

    pkg_size = os.path.getsize(src_pkg)
    print(f"source PKG size: {pkg_size} ({src_pkg})")
    print("verifying source PKG first ...")
    ok, _ = verify(src_pkg)
    if not ok:
        print("ERROR: source PKG is itself corrupt; aborting.")
        return 1

    tmp = out_exe + ".tmp"
    with open(bootloader_exe, "rb") as fsrc, open(src_pkg, "rb") as fpkg, open(tmp, "wb") as fout:
        fout.write(fsrc.read(prefix_len))
        while True:
            chunk = fpkg.read(4 * 1024 * 1024)
            if not chunk:
                break
            fout.write(chunk)

    expected = prefix_len + pkg_size
    actual = os.path.getsize(tmp)
    print(f"written: {actual} bytes (expected {expected})")
    if actual != expected:
        print("ERROR: size mismatch; aborting.")
        return 1

    print("verifying reconstructed exe ...")
    ok, _ = verify(tmp)
    if not ok:
        print("ERROR: reconstruction still corrupt; aborting.")
        return 1

    # Byte-compare archive region against PKG as a final guarantee.
    r = CArchiveReader(tmp)
    with open(tmp, "rb") as fe, open(src_pkg, "rb") as fp:
        fe.seek(r._start_offset)
        fp.seek(0)
        mismatches = 0
        while True:
            a = fe.read(4 * 1024 * 1024)
            b = fp.read(4 * 1024 * 1024)
            if not a:
                break
            if a != b:
                mismatches += sum(1 for x, y in zip(a, b) if x != y)
        print(f"archive-vs-PKG differing bytes: {mismatches}")
        if mismatches:
            print("ERROR: archive mismatch; aborting.")
            return 1

    if os.path.exists(out_exe):
        os.remove(out_exe)
    os.rename(tmp, out_exe)
    print("SUCCESS:", out_exe, os.path.getsize(out_exe), "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
