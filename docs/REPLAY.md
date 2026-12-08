# 回放工作流

`sample_data/one.jsonl` 是一个小的完整工具调用。输出包含一条空前缀检查点、一条首字符检查点和一条完成回执。换用较小的传输块时，输出可直接作字节比较。

```bash
python3.11 -B -m prefixrelay --read-size 1 < sample_data/one.jsonl
```

服务由输入驱动。通过管道实时消费时，每次先写完整的一行控制帧并刷新，读取输出的一方按行接收。静态回放文件和实时管道使用同一入口。

应用可使用 `prefixrelay.receipts.Inbox` 校验已知文本对应的回执。用 `expect` 登记会话、调用号、已知文本和检查点，再将输出管道交给 `read`。每个终态产生一个带调用标识的 `ReceivedResult`。消息缺段、字段冲突或指纹不符会报告 `ReceiptMismatch`。

`sample_data/interleaved.jsonl` 使用两个会话中的同一调用号，包含原始 UTF-8 和 JSON Unicode 转义。可使用同一命令替换输入文件进行回放。
