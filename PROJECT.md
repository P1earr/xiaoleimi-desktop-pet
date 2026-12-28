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
| Q版蕾米/ | 本机参考素材，已从当前版本移出，历史提交仍包含 |
| .build/、release/ | 本机构建缓存与成品，发布时只选当次成品 |

## 发布检查

- [ ] 核对素材分发范围和代码许可，检查仓库历史及个人信息。
- [ ] 核对新文件是否已纳入 Git，清点旧版 PowerShell、C# 和 Qt 文件的用途。
- [ ] 从干净副本运行 `Start-Pet.cmd --verify`。
- [ ] 准备本机 Codex 小蕾米图集，执行 `packaging/build.ps1`。
- [ ] 在另一台 Windows 电脑验证安装、卸载、便携启动、任务监听、发送、续聊、提醒跳转和额度。
- [ ] 更新 README、版本记录和反馈入口，核对本次安装包、便携包和 SHA-256。
- [ ] 核对发布标签对应的提交，确认公开范围后发布。
