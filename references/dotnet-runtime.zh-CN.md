# Windows 上的 .NET 共享运行时

用户想了解多个 .NET 版本能否共存、想卸载旧补丁，或磁盘扫描发现运行环境时，先判断应用的实际依赖。单纯询问只做检查。已明确授权具体卸载项时，按范围逐项处理。不要把运行时文件夹放进大文件暂存或永久删除清单。

## 先识别候选

- 读取已安装应用的完整名称、发布者、版本和卸载注册信息。区分用户可见的安装包、隐藏的 MSI 子组件和 Visual Studio 管理的组件。注册表显示的构建号可能不同于 .NET 运行时版本，不能把这些行当成多份可清理的软件。
- 分别使用存在的 x64、x86、Arm64 宿主运行 `dotnet --list-runtimes` 和 `dotnet --list-sdks`。按实际安装根目录、架构、共享框架、主版本和次版本分组，再按数值比较补丁号。不要仅依赖 PATH 中的 dotnet，也不要凭安装目录猜应用位数。
- 只有同一组存在更新的稳定补丁，才把旧补丁标为候选。桌面版可能同时带有 Microsoft.WindowsDesktop.App 和 Microsoft.NETCore.App，逐个核对该安装包涉及的框架是否都有替代。单独的基础运行时不能替代桌面组件。x64 与 x86 要分开保留。其他大版本、ASP.NET Core、SDK、预览版、旧式 .NET Framework、应用自带运行时均单独判断。
- 例子：x64 的 10.0.10 通常可以承接同系列 10.0.7。x64 的 8.0.17 即使存在，也不能作为删除 x86 的 8.0.14 的依据。示例不代表任何机器上的卸载授权。

## 验证并解释

检查安装器依赖、服务、计划任务和运行进程是否明确引用旧版本。只读取应用 `*.runtimeconfig.json` 的框架设置，检查 `framework`、`frameworks`、`rollForward`、`applyPatches`、环境覆盖和启动参数 `--fx-version` 等。自包含程序的 `includedFrameworks` 不代表要求安装同版本共享框架。发现精确绑定、禁用补丁前滚、依赖冲突或缺少替代时，先保留并说明原因。不要输出完整命令行、令牌或私人文档。

对重要应用，优先用同架构的可信 .NET 宿主在隔离进程中验证解析结果。可提取上述框架配置到临时文件，用 hostfxr 初始化运行配置并检查实际解析的框架版本，无需运行目标应用。记录访问失败、无法检查的单文件应用等盲区。版本解析成功不能保证完整业务功能正常。缺少依赖证据时，避免仅按安装日期、体积或停止支持日期卸载。

解释多版本共存时，区分跨大版本兼容与同系列旧补丁。按需读取 Microsoft Update 历史、安装日志和 `HKLM\SOFTWARE\Microsoft\.NET` 及版本子键的 `RemovePreviousVersion`。默认 always，never 保留，nextSession 延至管理员下次登录。安装事件只能证明安装时间。缺少证据时不要断言是 Windows 更新、应用捆绑或失败导致，不自行修改策略。

## 执行与验收

1. 记录磁盘可用字节和所有架构的框架快照。按完整产品名、位数、版本和注册标识唯一匹配已授权项目。核对安装来源、可用的重装渠道和微软签名。Visual Studio 管理的版本交给 Visual Studio Installer。
2. 通过 Windows 已安装的应用或该产品注册的官方卸载程序逐个处理。不要执行未经验证的注册表命令字符串，不批量匹配版本，不直接卸载隐藏的 MSI 子组件，不手删共享目录。避免自动重启或强关应用。
3. 每项完成后核对退出码、注册信息和各架构运行时差异，确认只有预期项消失，替代版本仍可解析。异常、退出失败、要求重启或影响范围扩大时先停下，保留日志。复测关键配置，报告未做的完整启动测试和实际空间变化。

参考微软的[版本选择规则](https://learn.microsoft.com/dotnet/core/versions/selection)、[卸载指南](https://learn.microsoft.com/dotnet/core/install/remove-runtime-sdk-versions)和[旧版本移除策略](https://learn.microsoft.com/dotnet/core/install/windows#choose-when-previous-versions-are-removed)。
