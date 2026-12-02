# 测试聊天使用本机 Codex 登录

前端继续通过 File Agent 后端收发消息。独立测试环境可以把聊天意图识别、Adaptive 规划、证据答案生成、聊天文档总结和回执润色交给本机 Codex CLI。CLI 使用现有 ChatGPT 登录。File Agent 的用户仍使用自己的测试账号。

在 `runtime/evidence-test/.env` 中填写以下配置。模型和传输方式可沿用成功运行过的 Harness 配置。代理按需设置，且仅传给聊天的 Codex 子进程。

```dotenv
CHAT_LLM_PROVIDER=codex-login
CHAT_CODEX_MODEL=gpt-6-luna
CHAT_CODEX_TRANSPORT=https
# CHAT_CODEX_PROXY_URL=http://127.0.0.1:7897
```

现有 `LLM_ENABLED` 及各聊天功能开关继续生效。将 `CHAT_LLM_PROVIDER` 设为 `openai-compatible` 即可切回原 API 配置，该值也是默认值。切换后用 `python scripts/run_evidence_test.py api` 和 `python scripts/run_evidence_test.py analysis` 重启聊天后端及分析 worker。

聊天适配器复用既有 Codex 无工具执行和结构化输出约束。模型调用每次最多等待60秒，并使用原有的聊天降级行为处理失败。此入口限定独立测试库。Harness、Shadow 评估、后台摘要、OCR 和各有专用模型入口的文件工具继续使用各自的配置。聊天的模型供应商与规划模式独立设置，已冻结的 Harness 候选仍由隔离验收入口加载。

自动验收用固定假响应覆盖意图识别、Adaptive 规划、证据回答客户端、文本总结、API 默认值及 CLI 失败处理。
