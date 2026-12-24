# Finder 安装窗口

在 macOS 上使用。脚本只在指定的安装卷根目录写入 `.DS_Store` 和隐藏背景文件 `.background/openINTP.tiff`，不会打开 Finder 或更改 Finder 偏好。

安装卷需要包含 `openINTP.app` 以及名为 `拖到这里安装`、目标为 `/Applications` 的符号链接。Finder 背景别名依赖卷名、创建时间和文件编号，因此请在创建并挂载可写镜像后生成布局。直接复制本地暂存目录的布局可能导致背景丢失。

## 构建步骤

在源目录根部执行以下命令。需要 Xcode 命令行工具和 Python 3。将 `STAGE` 指向已准备好的安装内容目录，`OUTPUT` 指向一个尚不存在的最终 DMG 路径。环境与可写镜像都放在临时目录中，不安装全局 Python 包。

```sh
set -eu
: "${STAGE:?请指定打包目录}" "${OUTPUT:?请指定输出 DMG 路径}"
build="$(mktemp -d)"
python3 -m venv "$build/venv"
"$build/venv/bin/python" -m pip install -r Installer/requirements.txt
swift -module-cache-path "$build/ModuleCache" Installer/Background.swift "$build/openINTP.tiff"
hdiutil create -srcfolder "$STAGE" -volname openINTP -fs HFS+ -format UDRW "$build/writable.dmg"
mkdir "$build/mount"
hdiutil attach -nobrowse -noautoopen -readwrite -mountpoint "$build/mount" "$build/writable.dmg"
trap 'hdiutil detach "$build/mount"' EXIT
"$build/venv/bin/python" Installer/layout.py "$build/mount" --artwork "$build/openINTP.tiff"
hdiutil detach "$build/mount"
trap - EXIT
hdiutil convert "$build/writable.dmg" -format UDZO -o "$OUTPUT"
hdiutil verify "$OUTPUT"
```

若空间不足，为 `hdiutil create` 明确指定较大的 `-size`，预留至少 8 MB 供布局和文件系统开销。镜像转换完成后再进行签名与公证。

## 不挂载镜像的检查

在上面的虚拟环境和 TIFF 已准备好之后，可用以下命令验证坐标、背景写入和别名解析。测试使用空文件夹和占位文件，生成的测试别名只适用于这项检查。实际安装窗口仍需在打包后用 Finder 验收。

```sh
mkdir -p "$build/fixture/openINTP.app"
touch "$build/fixture/拖到这里安装"
"$build/venv/bin/python" Installer/layout.py "$build/fixture" --fixture --artwork "$build/openINTP.tiff"
```
