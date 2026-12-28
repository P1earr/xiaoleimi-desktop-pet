# XiaoLeimi 项目清单

| 目录或文件 | 用途 |
| --- | --- |
| README.md | 下载、启动、连接 Codex、使用与排错 |
| Start-Pet.cmd、requirements-wpf.txt | 源码启动与依赖 |
| python_pet/ | Python 主程序、动画、窗口交互、Codex 与网易云联动 |
| ui/ | WPF 主窗口、菜单与额度界面 |
| assets/ | 运行时动画与光标 |
| ASSET-USAGE.md、packaging/remielle/ | 本项目改动记录与上游声明 |
| packaging/ | 构建脚本、启动器、安装器及便携包 |
| .codex/hooks/ | 可选的源码项目事件监听 |
| python_pet/backend_checks.py、wpf_checks.py | 后台与界面自检 |
| .build/、release/ | 本机构建缓存与成品，发布时只选当次成品 |
## 程序如何运行

源码版由 `Start-Pet.cmd` 启动，入口是 `python_pet.wpf`。界面定义在 `ui/`，动画和交互由 Python 控制。安装版和便携版通过 `XiaoLeimi.exe` 启动内置 Python。

桌宠只读查询本机 Codex 会话。发送消息和查询额度时调用本机 Codex App Server。各项目的配置和提醒保存在当前用户的 `%LOCALAPPDATA%\CodexDesktopPet` 目录。

## 开发与维护

在仓库根目录运行 `.\Start-Pet.cmd --verify` 执行后台和 WPF 自检。构建前请按[开发指南](docs/guide.md)准备本机图集和依赖，再用 PowerShell 7 运行 `.\packaging\build.ps1`。

`main` 存放源码，`downloads` 存放已校验的安装包、便携包和 SHA-256。下载链接指向具体提交，方便同一版本的不同构建分别核对。

[版本记录](CHANGELOG.md) · [素材来源](ASSET-USAGE.md) · [问题反馈](https://github.com/P1earr/xiaoleimi-desktop-pet/issues/new)
