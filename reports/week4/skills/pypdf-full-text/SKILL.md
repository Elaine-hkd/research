---
name: pypdf-full-text
description: Dump the full text of a PDF to a txt file with pypdf/PyPDF2 - page joining, None pages, encrypted files, and the API differences between pypdf 3/4/5 and the legacy PyPDF2 package. Includes a per-page sanity check that catches scanned pages and empty extractions. Use when a task asks for the entire document's text as one file.
description_zh: "用 pypdf/PyPDF2 抽全文并处理页间拼接、空页、加密与新旧 API 差异"
description_en: "Extract whole-PDF text with pypdf/PyPDF2 and sanity-check pages"
agent_created: true
---

# pypdf / PyPDF2：抽取整篇文本

先确认环境里到底是哪个包名：**同一个仓库可能叫 `pypdf`（PyPDF2 的后继）**，`import PyPDF2` 不一定能用。

## 0. 探测（别猜包名）

```bash
python3 -c "
import importlib
for m in ('pypdf','PyPDF2'):
    try:
        mod=importlib.import_module(m)
        print(m, 'OK', getattr(mod,'__version__','?'), mod.__file__)
    except Exception as e:
        print(m, '--', type(e).__name__)
"
```

两个都装了就**优先用 `pypdf`**（PyPDF2 4.x 起已停止维护）。旧 API `PdfFileReader` 在 3.0 起被删，见到就说明文档过时了。

## 1. 抽取骨架

```python
from pypdf import PdfReader          # 老环境：from PyPDF2 import PdfReader

SRC = "input/xxx_input.pdf"
OUT = "output/xxx/output.txt"

reader = PdfReader(SRC)
if getattr(reader, "is_encrypted", False):
    reader.decrypt("")               # 空口令 PDF 很常见

pages = [(p.extract_text() or "") for p in reader.pages]
text = "\n".join(pages)

open(OUT, "w", encoding="utf-8").write(text)

# 每页字符数分布 —— 一眼看出哪页是扫描件
print(len(reader.pages), [len(x) for x in pages])
```

## 2. 关键决策

| 问题 | 选择 | 说明 |
|---|---|---|
| 页间分隔 | `"\n".join(...)` | 多数判据按行比；用 `"\n\n"` 会多出空行。需要分页符可用 `"\n\f"`，但要确认判据接受 |
| 空页 | `or ""` | `extract_text()` 返回 `None` 是常态 |
| 结尾换行 | 不追加 | 追加 `\n` 会让"最后一行之后"多一个空行 |
| 加密 | `decrypt("")` 后重试 | 仍失败就报"有口令"，不要静默产出空文件 |
| 扫描件 | 单页字符数 ≈ 0 | pypdf 无 OCR 能力，直接说明需要 OCR，别硬编 |

## 3. 常见坑

- **提取质量弱于 pdfplumber**：pypdf 的 `extract_text()` 在复杂版式上会丢空格、乱序。若字符数明显偏少或出现整页 0 字符，换 `pdfplumber` 交叉验证。
- **同名包混淆**：`pip show pypdf` 与 `pip show PyPDF2` 是两回事，import 到哪个看 `__file__`。
- **页面对象惰性读取**：`reader.pages[i]` 每次访问都会重新解析，遍历一遍就缓存结果，别在循环里反复 `reader.pages[i].extract_text()`。
- **超长文档**：几百页时逐个 `extract_text()` 会慢，但仍比 OCR 快；先跑前 3 页确认质量再全量。

## 4. 自检

```python
chk = open(OUT, encoding="utf-8").read()
assert chk.strip(), "输出为空"
empty_pages = [i for i, x in enumerate(pages) if not x.strip()]
print("chars", len(chk), "| empty pages", empty_pages)
print("head", repr(chk[:80]))
print("tail", repr(chk[-80:]))
```

- 空页比例 > 20% → 基本是扫描件或抽错文件。
- 与 `len(reader.pages)` 对齐：有页就应有内容。
- 抽 3 行人工读：句子通顺、没有把两栏粘成一句。
