# 真实离线数据

[数据清单](manifest.json)记录下载地址、大小和文件校验值。原始文件位于项目根目录下的 `.local/real-data-v1/raw/`，供离线评测和交易数据检查。

| 原文件 | 内容 |
| --- | --- |
| `csds-train.json` | CSDS 训练分集，9,101 段真实中文客服会话 |
| `csds-val.json` | CSDS 验证分集，800 段真实中文客服会话 |
| `csds-test.json` | CSDS 测试分集，800 段真实中文客服会话 |
| `online-retail.csv` | UCI Online Retail，541,909 行真实交易明细 |

CSDS 含上游人工摘要和关键轮次标注，目前只作本地离线评测。UCI Online Retail 使用 CC BY 4.0。项目活动知识库位置和数据库说明见[数据总览](../README.md)。
