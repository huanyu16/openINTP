# Apple Silicon 离线运行环境

兼容版使用 CPython 3.12.12、MLX 0.32.5、MLX Metal 0.32.5 和 MLX LM 0.32.2。39 个 Mach-O 的 arm64 最低部署版本中，最高值是 macOS 15.0。MLX 的 Python 扩展、libmlx 和 libjaccl 共同决定了下限。Swift 程序和其余组件也要分别检查。

实测系统是 macOS 27.2.1。已核对隔离路径、动态库、签名、SQLite、Tcl、protobuf，并用实际模型运行了原有 brain.py 的 ping 和 observe。macOS 15 和 26 尚未实机测试。

## 复现构建

在源码根目录启动终端，准备以下三个变量。新建目录应在可写的构建区内，保持与两个输入源分离。

- `PY312` 指向 uv 提供的原生 arm64 CPython 3.12.12 独立解释器。
- `MLX_ENV` 指向包含上述 MLX 生态及其依赖的受信任本地虚拟环境。全部包版本记录在成品的 `runtime.json`。
- `OUT` 指向尚不存在的目标目录。

先用本地依赖生成基础版本。脚本按 MLX LM 的依赖关系选择发行包，跳过原虚拟环境的启动脚本、路径注入文件、编译缓存和构建工具。标准库的配置前缀在导入时解析，运行时不依赖构建机器的目录结构。

```sh
"$PY312" -I -B Runtime/build_runtime.py --venv "$MLX_ENV" --output "$OUT"
```

若基础版本已经使用目标轮子，可直接验证。若它采用 macOS 27 构建，在新的基础版本副本中执行下一段，保留原始环境。下列命令使用 [MLX 官方 PyPI 发布页](https://pypi.org/project/mlx/0.32.5/#files) 和 [MLX Metal 官方 PyPI 发布页](https://pypi.org/project/mlx-metal/0.32.5/#files) 中同一版的 macOS 15 arm64 构建。下载阶段需要网络，推理阶段可离线。程序只在新目录内改动，两个包都通过 SHA-256 校验后才开始替换。

```sh
"$PY312" -I -B - "$OUT" "${OUT}-compat" <<'PY'
import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path("Runtime").resolve()))
import build_runtime as builder

src, dst = map(lambda p: Path(p).resolve(), sys.argv[1:])
if dst.exists() or dst.is_relative_to(src):
    raise ValueError("请使用独立的新目标目录")
wheels = {
    "mlx-0.32.5-cp312-cp312-macosx_15_0_arm64.whl": (
        "bc/0f/7627a22bb471231c4e0c4bd0e451d30920a3dd7e4b51f09ebbb2b0a5eb02",
        "2d6eb9f9253459670177caada380e6ff7bada9fadd86344ed02465d1d0fc6cef"),
    "mlx_metal-0.32.5-py3-none-macosx_15_0_arm64.whl": (
        "28/1a/7c90ef75e831b9cc8ce01b8461d04b05ce9579318c77723131e1097ddfc6",
        "4d1803083d1d04092ebb0fdbc1e204bbc6c4c1ddce3732a2409b33ff3b04e26c"),
}
replace = {"mlx", "mlx-0.32.5.dist-info", "mlx_metal-0.32.5.dist-info"}
def ignore(directory, names):
    return replace if Path(directory) == src / builder.SITE else set()

with tempfile.TemporaryDirectory(dir=dst.parent) as scratch:
    scratch = Path(scratch)
    for name, (urlpath, digest) in wheels.items():
        url = f"https://files.pythonhosted.org/packages/{urlpath}/{name}"
        subprocess.run(["curl", "--fail", "--show-error", "--silent", "--output",
                        scratch / name, url], check=True)
        if hashlib.sha256((scratch / name).read_bytes()).hexdigest() != digest:
            raise ValueError(name)
    root = scratch / "runtime"
    shutil.copytree(src, root, ignore=ignore, copy_function=shutil.copy)
    site = root / builder.SITE
    for name in wheels:
        entries = []
        with zipfile.ZipFile(scratch / name) as wheel:
            for rel in map(Path, wheel.namelist()):
                if not builder.keep_wheel_file(rel):
                    continue
                if rel.parts[0] not in replace:
                    raise ValueError(str(rel))
                out = site / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                with wheel.open(rel.as_posix()) as data, out.open("wb") as handle:
                    shutil.copyfileobj(data, handle)
                out.chmod(0o755 if out.suffix in {".so", ".dylib"} else 0o644)
                entries.append(rel)
        record = next(p.parent for p in entries if p.name == "METADATA") / "RECORD"
        with (site / record).open("w", newline="") as table:
            csv.writer(table).writerows((str(p), "", "") for p in entries + [record])
    manifest = json.loads((root / "runtime.json").read_text())
    manifest.update(builder.audit(root))
    manifest["compat_wheels_sha256"] = {k: v[1] for k, v in wheels.items()}
    (root / "runtime.json").write_text(json.dumps(manifest, indent=2) + "\n")
    builder.smoke(root)
    root.rename(dst)
builder.smoke(dst)
PY
```

## 验证和签名

```sh
RT="${OUT}-compat"
"$RT/bin/python3" -I -B Runtime/build_runtime.py --verify --output "$RT"
```

原模型目录通过 `MODEL` 指定。需要可用的 Metal 设备及原始模型文件。以下操作在本地检查按行返回的 JSON。

```sh
printf '%s\n' '{"op":"ping"}' '{"op":"observe","text":"自助机显示有余票，现场却提示已经全部卖完。"}' |
  env HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
  TOKENIZERS_PARALLELISM=false DO_NOT_TRACK=1 \
  "$RT/bin/python3" -I -B -u Core/brain.py --model "$MODEL"
```

打包时保留 `bin/python3` 的执行权限，并保持 `lib` 全部目录的相对位置，尤其是 MLX 的 `mlx.metallib`。构建器对通用 protobuf 扩展只保留原签名 arm64 切片。未更改任何二进制的部署版本字段。当前验证涵盖本机代码签名完整性，外部分发还要按发布者身份签名嵌套可执行文件与外层应用并单独验证公证状态。

CPython 的许可在 `lib/python3.12/LICENSE.txt`，依赖许可保留在各自的 `.dist-info` 目录。未在轮子中附带完整许可文本的三个 Apache 2.0 包使用同目录下 packaging 附带的 Apache 2.0 全文。运行环境中不含模型或个人研究数据。
