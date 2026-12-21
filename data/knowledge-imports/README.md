# 通用知识入库原文件

`blobs/<SHA-256>/source.pdf` / `source.html` / `source.md` / `source.txt` 是命令行入库保存的不可变原文件快照，已加入 `.gitignore`。正文不是从 JSON 自动生成的业务说明；元数据、权限、版本和切片位于 PostgreSQL。

使用项目根目录的 Python 虚拟环境：

```powershell
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli list
.\.venv\Scripts\python.exe -m smart_cs.ingestion.cli show <document_id>
```

本机已用来自网上的 PDF/HTML 原文件验证入库。原始来源与许可仍见 `../public-after-sales-v2/source_manifest.json`；本次通用导入清单在项目根目录 `.local/ingestion/acceptance/manifest.json`。

导入默认是草稿，不自动进入在线向量索引。详细步骤、快照位置、命令、发布与验证见 [第十一步实施记录](../../docs/implementation-history/11-ingestion.md)。
