# Windows 已安装的应用怎么判断

先回答最值得处理的几项，再按用途解释每组。给出“建议保留”“不用该功能可卸载”“疑似失效条目”“需单独核查的数据”及依据。用户只问能否删除时，全程只读。截图里遮挡或看不清的行标为无法判断，不猜测身份。

## 把条目对应到本机

1. 查 HKLM 和 HKCU 下 Uninstall 的 32、64 位视图，核对名称、发布者、版本、产品标识、安装位置和卸载器是否存在。区分主程序、安装包、隐藏的 MSI 组件。避免查询 Win32_Product 触发安装程序自修复。
2. 对商店和系统包，用 Get-AppxPackage 和 Get-AppxPackageManifest 对照包名、架构、显示名、版本和依赖。写明检查的账户范围。名称相同、带 Test 或版本较旧都不足以判断可删。
3. 对照正在运行的可执行文件和已加载模块的路径与版本，再查启动项、服务、计划任务、插件注册、驱动设备和程序依赖配置。不要输出完整命令行或读取聊天和文档内容。程序没运行或查不到静态引用，仍可能按需加载。无法核实的部分要说明。
4. 分盘测量程序、安装器缓存、插件、日志和用户数据，跳过链接与云端占位符，避免父子目录重复计数。设置里的 EstimatedSize 只作参考。主程序和卸载器均缺失时，先排除移动安装、自更新和离线磁盘，再标记疑似失效。不要清注册表凑空间。
5. 只有用户明确指定要卸载的产品才执行。核对目标、影响和重装途径，使用系统设置或可信的官方卸载方式，随后核查保留项、关键功能和各盘空间。不把安装目录、驱动、运行库或安装器缓存加入文件删除清单。

## 常见容易误判的条目

- **显卡与厂商工具**。查显示设备及驱动版本，区分驱动整包、图形设置面板、更新助手和可选的使用情况反馈。多个小条目可能仅对应安装器，不代表多套驱动。核对卸载器、服务指向和商店包身份，避免按日期批量卸载。Intel Computing Improvement Program 可按参与意愿取舍，移除更新助手前说明替代更新方式。
- **运行库**。Visual C++ 按代际和架构分别保留，v14 不能替代 2012、2013，x64 也不能替代 x86。VSTA 为其他软件提供脚本扩展，与 VS Code 独立。ASP.NET Core 也供本地服务使用，按 [.NET 核查步骤](dotnet-runtime.zh-CN.md) 查实际框架和位数。
- **系统包**。Windows App Runtime 的 Main、Singleton 和 DDLM 分担动态依赖、共享功能和框架使用期间的保护工作。不同 SDK 版本可共存。遇到 Test.DynDep.DataStore 先查清单是否对应某个 Main 包。WinGet 的 platform 和 winget 来源包提供软件源数据。默认保留。
- **可选功能**。编辑器、视频剪辑、手写识别和会议插件按使用需求判断。先查安装盘、项目备份、宿主软件和插件加载设置。单独卸载会议客户端未必移除了 Outlook 插件。
- **微信等自更新应用**。分别核查旧客户端、新客户端、子进程和用户目录。例如 WeChat、Weixin、xwechat 可同时出现，子进程名不能证明旧客户端仍在用。比较运行文件与补丁版本，保留可能待应用的更新、账号、聊天、附件和备份。旧插件与过期诊断日志分组，检查创建及修改时间、占用、故障排查需求与引用。只把确认范围的独立候选交给用户选择，完全退出后复核，按主流程先同盘暂存。复测登录、小程序、识别、音视频和附件，异常就还原，另获确认后才永久清理。

参考 [Intel 改进计划](https://www.intel.com/content/www/us/en/support/topics/idsa-cip.html)、[Visual C++ 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)、[Windows App SDK 部署架构](https://learn.microsoft.com/windows/apps/windows-app-sdk/deployment-architecture)和 [WinGet 软件源](https://learn.microsoft.com/windows/package-manager/winget/source)。
