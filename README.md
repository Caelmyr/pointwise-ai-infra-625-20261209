# Prefix Relay

Prefix Relay 接收推理网关转来的工具调用控制帧。试听编辑器使用前缀回执，比对正在生成的文字是否与本地记录一致。工具可以在同一根连接里交错发送不同会话的增量。采用完整文本前，编辑器还会等待独立的终态回执。

需要 Python 3.11。使用 Posix shell，在项目根目录运行。

```bash
python3.11 -B -m prefixrelay < sample_data/one.jsonl
python3.11 -B -m unittest discover -v
```

容器入口读取标准输入。

```bash
docker compose build
docker compose run --rm -T relay < sample_data/one.jsonl
```

[控制帧与回执契约](docs/SPEC.md)给出字段、边界和输出顺序。[回放工作流](docs/REPLAY.md)包含命令用例。
