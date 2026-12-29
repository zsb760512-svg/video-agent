# 选择导演模型

配置保存在 `assets/providers/`。可以用内置预设名，也可复制 JSON 到自己的工作目录，调整后传入该文件的路径。请只使用自己检查过的配置。远程调用会向所选服务器发送文字，可能产生费用。先确认字幕、时间码、摘要和编辑指令可以外发。原始媒体留在本地。

| 预设 | 接口 | 模型和鉴权 |
| --- | --- | --- |
| `deepseek-flash` 或 `deepseek` | `https://api.deepseek.com/chat/completions` | DeepSeek V4.1 Flash，模型 ID 为 `deepseek-flash`，从 `DEEPSEEK_API_KEY` 读取 |
| `local` | `http://127.0.0.1:1234/v1/chat/completions` | 先在本机启动兼容服务。将示例别名 `local-model` 换成该服务列出的模型 ID |
| `anthropic` | `https://api.anthropic.com/v1/messages` | Claude Haiku 4.5，使用 `ANTHROPIC_API_KEY`。若账号不可用，换成账号支持的模型 ID |
| `custom` | `http://127.0.0.1:8765/plan` | 自定义 JSON 服务的模板。服务需自行启动 |

DeepSeek 预设遵循[官方调用说明](https://api-docs.deepseek.com/)和 [JSON 模式指南](https://api-docs.deepseek.com/guides/json_mode/)，禁用思考模式。官方可能更新 Flash 对应的模型。Anthropic 预设按 [Messages API](https://platform.claude.com/docs/en/api/messages/create) 传递顶层系统指令并提取文本块，所用 ID 见[模型说明](https://platform.claude.com/docs/en/models/haiku-4-5/overview)。

## 配置其他服务

- `protocol` 选 `chat`、`anthropic` 或 `custom`。`url` 填完整 POST 地址。只接受 HTTPS 或本机回环 HTTP，不跟随重定向。请勿在地址或配置中保存凭据。
- `key_env` 填环境变量**名**，无需密钥时省略。程序只在发起本次请求时读取。官方密钥仅发往对应官方域名。代理和第三方服务需使用独立变量名。默认鉴权是 `Authorization` 加 `Bearer ` 前缀，Anthropic 使用 `x-api-key`。可用 `auth_header` 和 `auth_prefix` 调整，空字符串表示不加前缀。
- `timeout` 为单次网络操作超时秒数，`retries` 为额外重试次数（0 至 3），`max_tokens` 限制输出长度。超时、限流、临时服务错误或不完整 JSON 可触发重试，可能重复计费。设为 `"retries": 0` 可关闭重试。
- 自定义协议仅替换 `request` 中整个值匹配的占位符。`$model` 是模型名，`$system` 是系统指令，`$payload` 是原生数据对象，`$user` 是同一对象的 JSON 字符串，`$max_tokens` 是整数。模板无代码执行能力。示例见 [custom.json](../assets/providers/custom.json)。
- `response_path` 用对象键或数组下标逐层定位。例如 `["results",0,"text"]` 取第一项的文本，`[]` 取完整响应。最终值须是 JSON 对象或内容为 JSON 对象的字符串。仅支持非流式响应。

## 改地址、模型或导演意图

配置文件可用 `base_url` 代替 `url`，二者只填一个。`chat` 自动补 `/chat/completions`，`anthropic` 补 `/messages`，`custom` 采用给定地址。使用本地网关时将必要的 `/v1` 留在基础地址中。服务名称与 HTTP 协议彼此独立。

在项目根目录执行 `python3 video.py director-doctor --provider local --base-url http://127.0.0.1:1234/v1 --model local-model` 仅检查格式和依赖，不会验证余额或实际访问权。正式导出在 `direct` 后使用相同参数，可以追加 `--brief "保留人物表情，着重图解过程"`。改变意图会触发重新规划。完整示例见[导演说明](director.md)。

## 本机自检

从技能根目录运行下列命令。首条仅解析预设，第二条在 127.0.0.1 随机端口启动临时服务，用合成文字和虚构密钥验证三种请求格式、重试与错误处理。两条命令均不访问收费模型。

```bash
python3 -B -c 'from scripts import director_api as api; print(api.doctor(api.load_config("deepseek-flash")))'
python3 -B scripts/test_director_api.py
```
