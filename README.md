![小蕾米 · XiaoLeimi 1.0.1 — 跑步、写字、任务完成、听音乐、窗口栖息和打瞌睡](docs/animations/xiaoleimi.gif)

# 小蕾米 · XiaoLeimi

一只陪你写代码的 Windows 桌宠。Codex 工作时，她会低头写字。任务完成时，她会开心地跳起来，点一下未读气泡就能回到对应会话。

**Windows 10 / 11 x64 · 1.0.1 · 非商业同人项目**

[下载安装](#下载安装) · [连接 Codex](#连接-codex) · [使用与开发指南](docs/guide.md) · [项目清单](PROJECT.md) · [素材来源与改动](ASSET-USAGE.md)

<details>
<summary>展开查看六个动作的大图</summary>

| 拖动跑步 | Codex 写字 | 任务完成 |
| :---: | :---: | :---: |
| ![向右跑步](docs/animations/running.gif) | ![低头写字](docs/animations/writing.gif) | ![开心跳跃](docs/animations/completion.gif) |
| **听音乐** | **窗口栖息** | **打瞌睡** |
| ![戴耳机摇头](docs/animations/listening.gif) | ![坐在窗口边晃脚](docs/animations/perch.gif) | ![睡着后轻轻呼吸](docs/animations/nap.gif) |

</details>

## 功能介绍

- **Codex 联动**　监听本机多个工作区的任务，查看进度和未读结果，发送消息、续聊或查额度。
- **鼠标互动**　靠近时她会用 32 个方向跟随指针。点击角色可以摸头，左右移动时她会跟着蹭手。
- **窗口与屏幕边缘**　拖到窗口顶部附近松手，她会跳上去，随窗口移动。拖到屏幕左右边缘，她会藏起来，双击就能跳出。
- **日常陪伴**　闲置五分钟后打瞌睡。开启网易云联动后，播放音乐时会戴上耳机。
- **右键菜单**　调整大小、吸附范围、跟随最近点击的窗口和开机自启，也能打开动画图鉴。

## 下载安装

两种版本都自带 Python 和动画素材。已有桌宠在运行时，先从系统托盘退出。

| 下载 | 操作 |
| --- | --- |
| [安装版 EXE](https://github.com/P1earr/xiaoleimi-desktop-pet/blob/0f50969183339df26689579a481941d7e2a521de/XiaoLeimi-1.0.1-Setup.exe) | 在文件页点击下载图标，双击安装。默认安装到 `%LOCALAPPDATA%\Programs\XiaoLeimi`，可在 Windows 已安装的应用中卸载。 |
| [便携版 ZIP](https://github.com/P1earr/xiaoleimi-desktop-pet/blob/0f50969183339df26689579a481941d7e2a521de/XiaoLeimi-1.0.1-Portable.zip) | 下载后完整解压到一个文件夹，双击 `XiaoLeimi.exe`。移动目录前先关闭开机自启。 |

[SHA-256 校验值](https://github.com/P1earr/xiaoleimi-desktop-pet/blob/0f50969183339df26689579a481941d7e2a521de/SHA256SUMS.txt) · [使用说明](packaging/使用说明.txt)

## 连接 Codex

**安装版和便携版无需开启 Hook。** 小蕾米通过本机 Codex 会话数据识别任务进度和完成状态，通过 Codex App Server 发送消息和查询额度。

如果你在 Codex 中打开了小蕾米源码项目，想接收这个项目的工具调用、等待审批和中断事件，可以按[源码项目 Hook 设置](docs/guide.md#可选的源码项目-hook)审核并启用。权限申请仍在 Codex 中处理。

1. 在 Windows 版 Codex 登录自己的 ChatGPT 账号，完成一次本地对话。
2. 右键小蕾米，选择「Codex 连接」，点击重新检测，查看登录、会话读取和额度状态。
3. 在 Codex 里发一条任务，观察写字动画和完成提醒。点击未读气泡打开会话，权限请求在 Codex 内处理。

只想体验桌宠时可以直接启动。遇到连接问题或需要从源码运行，请看[使用与开发指南](docs/guide.md)。

## 版本与反馈

[更新记录](CHANGELOG.md) · [提交问题](https://github.com/P1earr/xiaoleimi-desktop-pet/issues/new)

反馈时请注明 Windows 版本、安装版或便携版、复现步骤和预期效果。截图请遮住账号、会话内容和本机路径。

## 代码许可

© 2026 P1earr · [XiaoLeimi 非商业代码许可 1.0](LICENSE)

欢迎为非商业目的学习、使用、修改和免费分享原创代码。分享时请保留署名、项目链接和许可全文，修改版请简述改动。商业用途需事先取得作者书面许可。角色素材和第三方依赖各自适用原权利人的条款。

## 素材与致谢

感谢上游作者同意本项目在非商业同人交流范围内使用、修改部分素材，并随 GitHub 项目和免费安装包发布。基础图集来自 [HanaAyane / 小蕾米](https://github.com/HanaAyane/remielle-codex-pet)，基于《绝区零》公开素材，经人工编辑和 AI 辅助重绘。角色及官方素材相关权利归米哈游及其他权利人。详见[本项目改动记录](ASSET-USAGE.md)、[上游素材说明](packaging/remielle/ASSET-USAGE.md)和[版权声明](packaging/remielle/NOTICE.md)。
