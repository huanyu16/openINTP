"""Write an icon-view Finder window to the root of a mounted, writable installer.

Run with the virtual environment that contains the pinned dependencies.
An alias depends on the volume and file IDs, so run AFTER attaching the UDRW
image and BEFORE detaching and converting to UDZO. Never opens Finder.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from ds_store import DSStore
from mac_alias import Alias

HERE = Path(__file__).resolve().parent
POSITIONS = {"openINTP.app": (160, 184), "拖到这里安装": (520, 184)}
WALLPAPER = ".background/openINTP.tiff"


def layout(root, fixture=False, artwork=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir() or root == Path("/"):
        raise ValueError("Expected an installer volume root")
    if not fixture and not root.is_mount():
        raise ValueError("Pass the mounted UDRW volume, not the staging folder")
    if not (root / "openINTP.app").is_dir() or (root / "openINTP.app").is_symlink():
        raise ValueError("Expected openINTP.app at volume root")
    if not fixture and (not (root / "拖到这里安装").is_symlink()
                        or os.readlink(root / "拖到这里安装") != "/Applications"):
        raise ValueError("Expected 拖到这里安装 -> /Applications")
    bg = root / WALLPAPER
    if bg.parent.is_symlink() or bg.is_symlink() or (root / ".DS_Store").is_symlink():
        raise ValueError("Refusing indirect destinations")
    bg.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".layout-") as scratch:
        tmp = Path(scratch)
        if artwork:
            shutil.copyfile(artwork, tmp / "image.tiff")
        else:
            subprocess.run(["/usr/bin/swift", str(HERE / "Background.swift"),
                            str(tmp / "image.tiff")], check=True)
        (tmp / "image.tiff").replace(bg)
        alias = Alias.for_file(str(bg))
        if fixture:
            # A test folder on the system disk has unrelated parent IDs and paths.
            alias.volume.name = b"openINTP"
            alias.target.cnid_path = [alias.target.folder_cnid]
            alias.target.carbon_path = b"openINTP:.background:\x00openINTP.tiff"
            alias.target.posix_path = b"/.background/openINTP.tiff"
        elif alias.target.posix_path != b"/.background/openINTP.tiff":
            raise ValueError("Alias would point outside the volume")
        alias.volume.posix_path = b"/Volumes/" + alias.volume.name
        data = alias.to_bytes()
        path = tmp / "store"
        with DSStore.open(str(path), "w+") as store:
            view = store["."]
            view["vSrn"] = ("long", 1)
            view["icvl"] = ("type", b"icnv")
            view["bwsp"] = dict(WindowBounds="{{220, 140}, {680, 396}}",
                                ShowPathbar=False, ShowSidebar=False, ShowStatusBar=False,
                                ShowTabView=False, ShowToolbar=False, ContainerShowSidebar=False,
                                PreviewPaneVisibility=False, SidebarWidth=0)
            view["icvp"] = dict(viewOptionsVersion=1, backgroundColorRed=1.0,
                                backgroundColorGreen=1.0, backgroundColorBlue=1.0, arrangeBy="none", iconSize=112.0,
                                textSize=14.0, gridSpacing=100.0, gridOffsetX=0.0,
                                gridOffsetY=0.0, showItemInfo=False, showIconPreview=True,
                                labelOnBottom=True, scrollPositionX=0.0, scrollPositionY=0.0,
                                backgroundType=2, backgroundImageAlias=data)
            for name, pos in POSITIONS.items():
                store[name]["Iloc"] = pos
        with DSStore.open(str(path), "r") as store:
            for name, pos in POSITIONS.items():
                if store[name]["Iloc"] != pos:
                    raise ValueError("Icon coordinates did not round-trip")
            decoded = Alias.from_bytes(store["."]["icvp"]["backgroundImageAlias"])
            if os.fsdecode(decoded.target.posix_path) != "/" + WALLPAPER:
                raise ValueError("Background alias did not round-trip")
        path.replace(root / ".DS_Store")
    print("Verified icon coordinates and background alias.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mountpoint")
    parser.add_argument("--artwork", type=Path, help="Already rendered Background.swift TIFF")
    parser.add_argument("--fixture", action="store_true", help="Generate test data in a mock folder only")
    args = parser.parse_args()
    if args.fixture and (Path(args.mountpoint).is_mount() or not (Path(args.mountpoint) / "拖到这里安装").is_file()):
        parser.error("A fixture requires a regular placeholder file named Applications")
    layout(args.mountpoint, args.fixture, args.artwork)
