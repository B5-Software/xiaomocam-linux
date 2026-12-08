#!/usr/bin/env python3
"""Import the PocketDeck MT6735 CONSYS driver and apply XiaomoCamera's port."""

from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


POCKETDECK_REVISION = "f60c24d3cdd8e3b0fe510a6a3152adacb47b2856"
LINUX_PORT = Path(__file__).resolve().with_name("mt6735_wcn_linux73.patch")


def main():
    if len(sys.argv) != 3:
        sys.exit("Usage: apply_mt6735_wcn.py <linux_dir> <pocketdeck_checkout>")

    misc = Path(sys.argv[1]).resolve() / "drivers" / "misc"
    dest = misc / "mediatek"
    marker = dest / ".xiaomocam-wcn-source"
    if dest.exists() and not marker.is_file():
        sys.exit(f"Existing MediaTek directory has no XiaomoCamera source marker: {dest}")

    kconfig = misc / "Kconfig"
    makefile = misc / "Makefile"
    kconfig_text = kconfig.read_text()
    makefile_text = makefile.read_text()
    source = 'source "drivers/misc/mediatek/Kconfig"\n'
    anchor = 'source "drivers/misc/rp1/Kconfig"\n'
    if source not in kconfig_text and kconfig_text.count(anchor) != 1:
        sys.exit(f"Kconfig anchor not found in {kconfig}")

    archive = subprocess.check_output(
        ["git", "-C", sys.argv[2], "archive", POCKETDECK_REVISION, "device/wcn"]
    )
    with tempfile.TemporaryDirectory() as directory:
        with tarfile.open(fileobj=BytesIO(archive)) as tar:
            tar.extractall(directory, filter="data")
        tree = Path(directory) / "device" / "wcn"
        subprocess.run(["git", "apply", str(LINUX_PORT)], cwd=tree, check=True)
        dest.mkdir(exist_ok=True)
        marker.write_text(POCKETDECK_REVISION + "\n")
        shutil.copytree(tree, dest, dirs_exist_ok=True)

    if source not in kconfig_text:
        kconfig.write_text(kconfig_text.replace(anchor, anchor + source, 1))
    if not any(line.split() == ["obj-y", "+=", "mediatek/"]
               for line in makefile_text.splitlines()):
        makefile.write_text(makefile_text.rstrip("\n") + "\nobj-y\t\t+= mediatek/\n")
    print(f"[OK] Imported PocketDeck CONSYS at {POCKETDECK_REVISION}")


if __name__ == "__main__":
    main()
