# 工程组成

项目领域和题目领域均为 AI Infra 与底层算法，子方向为流式解析。项目输入是工具网关的控制帧，解码文字用于校验编辑器收到的前缀。

## 功能模块

| 编号 | 职责 | 接口 | 核心文件 | 契约测试 |
| --- | --- | --- | --- | --- |
| M1 | 控制帧 | `Frame`、`Command` | `prefixrelay/wire/framing.py`、`prefixrelay/wire/commands.py` | `tests/test_wire.py` |
| M2 | 字符串实参 | `StringArgument` | `prefixrelay/text/alphabet.py`、`prefixrelay/text/reader.py` | `tests/test_text.py` |
| M3 | 字符回执 | `PrefixLedger`、`Receipt`、`Transcript` | `prefixrelay/receipts/digest.py`、`prefixrelay/receipts/events.py`、`prefixrelay/receipts/verify.py`、`prefixrelay/receipts/inbox.py` | `tests/test_receipts.py` |
| M4 | 活动调用 | `Relay`、`CallRegistry` | `prefixrelay/relay/service.py`、`prefixrelay/relay/registry.py` | `tests/test_relay.py` |

## 边界用例

| 编号 | 场景 | 入口 | 测试 |
| --- | --- | --- | --- |
| TRAP-55 | 物理帧任意切分 | `prefixrelay/wire/framing.py` | `tests/test_wire.py::TestFraming::test_all_one_cut_positions` |
| TRAP-56 | JSON 字符转义与原字节 | `prefixrelay/text/reader.py` | `tests/test_text.py::TestStringArgument::test_encoded_and_literal_text_match` |
| TRAP-57 | 交错调用和重用 | `prefixrelay/relay/service.py` | `tests/test_relay.py::TestRelay::test_distinct_addresses_and_reuse` |
| TRAP-58 | 控制行超限及后续恢复 | `prefixrelay/wire/framing.py` | `tests/test_wire.py::TestFraming::test_oversize_line_releases_and_recovers` |
