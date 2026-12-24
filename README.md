# wechat2clawbot2muse

把微信变成你的 AI 助理（Muse）的主通道：基于腾讯官方 ClawBot / iLink Bot 协议的干净实现（clean-room），不依赖任何第三方桥接项目。

在微信里和 Muse 聊天、派任务、收推送（简报、提醒、每日内容），Muse 的回复直接回到微信。已在真实日常使用中连续运行多日。

## 为什么再做一个

同类项目大多解决"能收发"，这个项目解决"长期当主通道用"的问题，几个为真实使用打磨的设计：

- **防重复发送**：发送结果不确定（服务器已收、连接却断）时不盲目重试；10 分钟内相同文本自动去重；确需重发加 `【重复发送】` 标签区分。outbox 文件原子认领，多实例不会重复发同一条。
- **延迟信号**：收到消息立刻显示"正在输入"；10 秒内没有正式回复，先发一句"收到，正在处理，稍等一下。"——你不用猜它是不是卡了，也不用盲目重发。
- **引用还原**：iLink 协议只给被引用消息的 ID、不给内容。桥接维护本地消息索引（最近 500 条），把引用还原成 `[引用: 原文]` 再交给 AI，上下文不断裂。
- **碎消息合并**：连发的多条短消息合并成一条再处理，避免 AI 逐条抢答。
- **镜像留存**：全部收发按时间记入 `mirror.jsonl`。配合 AI 侧的定时同步，可把对话按**内容语义**归类镜像到主题旁聊（简报/学习/提醒/其他），既留存又能排查延迟与丢失。过渡应答句不收录。
- **保活**：systemd 托管（`Restart=always`）+ 心跳文件 + 外部巡查兜底；宿主被暂停唤醒后自动恢复、补处理排队消息。
- **只认主人**：只接受绑定账号（`ilink_user_id`）的消息，其他人一律忽略。凭证存本地 `credentials.json`（权限 600），永不打印。

## 功能

- 文字收发（长轮询 `getUpdates` / `sendMessage`）
- 图片 / 文件 / 视频收发（iLink CDN，AES-128-ECB 加解密）
- 引用消息还原、碎消息合并、"正在输入"状态
- 主动推送（需先有一次入站消息建立 `context_token`）
- 扫码绑定（`login` 子命令生成二维码，微信扫码确认）

## 架构

```
微信 <--iLink协议--> bridge.py daemon
                        ├─ inbox/*.json    入站消息（AI 侧轮询消费）
                        ├─ outbox/*.json   出站队列（写文件即发送）
                        ├─ media/          收到的附件
                        └─ mirror.jsonl    全部收发镜像日志
```

桥接本身不绑定任何 AI 框架：入站落文件、出站读文件。Muse 侧用 hook/cron 轮询 inbox、把回复写进 outbox；换成别的 agent 框架同样成立。Muse 侧胶水层（入站唤醒、延迟信号、镜像归类、保活）的完整设计见 [docs/claude-side.md](docs/claude-side.md)。

## 快速开始

```bash
pip install -r requirements.txt
python3 bridge.py login     # 生成 qr.png，微信扫码绑定
python3 bridge.py daemon    # 启动守护进程
python3 wxsend.py "你好"    # 主动推送一条到微信
```

长期运行参考 `examples/ilink-daemon.service`（systemd）。

## 协议

实现依据腾讯官方 iLink Bot 协议文档（openclaw-weixin 仓库 `docs/protocol_zh_CN.md`），本项目为独立实现，未复制任何第三方桥接项目代码。

## 已知限制

- 语音消息只能拿到微信转写文本（如有）。
- 主动推送需要先收到过一条入站消息（`context_token`）。
- 宿主进程被系统暂停期间消息会排队，恢复后补处理；冷启动延迟取决于你的巡查/唤醒机制。

## License

MIT
