# openINTP for Mac

把一个一直想弄明白的问题交给 openINTP。它会整理几种可能的解释，把后来的观察和旧问题放在一起复查，遇到值得追问的发现再提醒你。

**[直接下载 openINTP 0.4.1 · Apple 芯片 Mac · 2.09 GB](https://github.com/huanyu16/openINTP/releases/download/v0.4.1/openINTP-0.4.1-arm64.dmg)** · [版本说明](https://github.com/huanyu16/openINTP/releases/tag/v0.4.1) · [SHA-256 校验文件](https://github.com/huanyu16/openINTP/releases/download/v0.4.1/openINTP-0.4.1-arm64.dmg.sha256)

适用于 Apple 芯片 Mac，最低部署目标为 macOS 15.0。实机环境为 macOS 27.2.1。安装包内含离线模型和运行环境，无需登录或配置 API Key。**本版尚未通过 Apple 公证，macOS 可能会阻止首次打开。**

![首次打开 openINTP 的个人问题输入界面](docs/first-launch.png)

## 从安装到第一条研究

1. 点击上方「直接下载」，打开下载好的 DMG。把 openINTP 拖到「拖到这里安装」，复制完成后从「应用程序」打开 openINTP。
2. 写下一个自己关心的问题，或者跳过。从「帮助」菜单可以重新进入引导。对已有用户，升级沿用原来的完成状态。
3. 自行选择是否开启系统提醒。关闭提醒后，研究结果仍会保存在应用里。
4. 在研究页查看分析，补充证据或继续问。点「追踪问题」可开始另一个方向。菜单栏和 ⌃⌥空格 可打开快速提问，快捷键被占用时请用菜单。
5. 关闭窗口后，应用留在菜单栏。按 ⌘Q 完全退出，下一次打开时恢复未完成的任务。没有注册登录启动项。Mac 休眠、关机或应用退出时不会计算。

## 本机数据与研究范围

应用只使用个人资料库。已存在的旧版本示例记录保持原样，应用不读取、更新或导出这些记录。个人记录保存在本机的 `~/Library/Application Support/openINTP/openintp.sqlite3`。导出的 JSON 面向阅读，不能代替完整数据库备份。要保存完整副本请退出应用后复制该数据库。应用包和 DMG 不含用户资料。

AppKit 管理窗口、菜单、快捷键和通知。WKWebView 加载包内界面，只通过私有进程管道连接内置 Python 核心，无需启动网页服务。模型第一次使用时载入，空闲约十分钟后释放。主动打开外部来源链接会在系统浏览器中访问相应网站。

自主研究能执行排队模拟、用已有盲测记录复核模型判断，并对用户的问题建立解释、根据材料追问。模拟、复核结果、推测和直接证据分开记录。初始研究方向由开发者给定，个人问题可以参与后续选题。材料不足时会等新证据。离线版没有自动联网搜索，也不会自行执行新生成的任意实验代码。

新资料库的第一轮模拟结束约 90 秒后安排下一轮，之后通常每 4 小时选择一次方向，滚动 24 小时最多 8 轮自动尝试。手动推进和追问另计。单独的自动复查开关控制材料匹配和追问。只有新的模拟、复核和已核查的公开资料可以进入通知候选，私人对话及模型猜想不会出现在通知正文中。通知需用户授权，按当地时间 9–21 点、24 小时最多一次处理，已读和暂停的方向不发。授权后以系统实际通知设置为准。

## 构建

需要 Apple 芯片 Mac 和 Xcode 命令行工具。可按 [Runtime/compat.md](Runtime/compat.md) 准备离线环境。模型来自 [MLX 社区的 Qwen3 4B Instruct 2507 四位量化版本](https://huggingface.co/mlx-community/Qwen3-4B-Instruct-2507-4bit)。也可复用已验证成品的只读资源。以下命令从源码根目录运行。

```sh
export WORK="$(mktemp -d)"
export RUNTIME="/Applications/openINTP.app/Contents/Resources/runtime"
export MODEL="/Applications/openINTP.app/Contents/Resources/Model"
./build.sh release "$WORK/openINTP.app"
(cd Core && "$RUNTIME/bin/python3" -B -m unittest discover -q)
```

[安装镜像构建说明](Installer/README.md)记录 Finder 布局和校验流程。当前运行环境与主程序最低部署版本为 15.0，未在 15 和 26 真机上验证。成品使用本机临时签名，未做 Developer ID 签名与 Apple 公证。其他 Mac 打开下载的文件时可能被系统拦截。

## 验收

在独立的临时目录中使用 QA 构建。生产包不编入自动点击和截图工具。测试程序不会选择打开系统通知。sample 是测试用例名，输入固定的合成问题，仅写入指定的临时资料库。

```sh
./build.sh qa "$WORK/QA.app"
run_case() {
    OI_CASE="$1" OI_FOLDER="$WORK/$2" "$WORK/QA.app/Contents/MacOS/openINTP"
}
run_case sample first
run_case reopen first
run_case own dialogue
run_case background scheduled
```

每个测试目录下都有步骤日志与 PASS / FAIL 结果。background 等待一次真实定时调度。实际通知送达和其它硬件上的启动需另行验证。
