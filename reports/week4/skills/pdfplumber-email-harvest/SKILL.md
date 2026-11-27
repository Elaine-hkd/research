---
name: pdfplumber-email-harvest
description: Harvest every email address from a PDF with pdfplumber plus a tolerant regex, including addresses split across lines, wrapped words, or only present as mailto hyperlinks. Covers dedupe-and-ordering policy and exact-output formatting. Use when a task asks to pull all email addresses (or similar entities) out of a document into a txt file.
description_zh: "用 pdfplumber + 正则从 PDF 里捞全邮箱地址，处理跨行断字、mailto 链接、去重与顺序"
description_en: "Extract all email addresses from a PDF with pdfplumber and a tolerant regex"
agent_created: true
---

# pdfplumber：批量抽取邮箱地址

抽实体的难点不是正则，而是**PDF 会把一个邮箱拆开**（换行、两端对齐插空格、连字符断行）。
所以策略是：先按原文抽，再按"去换行"的副本抽，取并集。

## 1. 抽取骨架

```python
import re, pdfplumber

SRC = "input/xxx_input.pdf"
OUT = "output/xxx/output.txt"

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", re.I)
found = []

with pdfplumber.open(SRC) as pdf:
    for page in pdf.pages:
        t = page.extract_text() or ""
        # 1. 原文
        found += EMAIL.findall(t)
        # 2. 去掉换行/多余空格后重找（处理 name@\nexample.com、a @ b.com）
        flat = re.sub(r"\s+", "", t)
        found += EMAIL.findall(flat)
        # 3. 超链接里的 mailto:（正文里可能根本没写出来）
        for h in (page.hyperlinks or []):
            uri = h.get("uri") or ""
            if uri.lower().startswith("mailto:"):
                found.append(uri[7:].split("?")[0])

# 去重保序
seen, uniq = set(), []
for e in found:
    k = e.lower()
    if k not in seen:
        seen.add(k); uniq.append(e)

open(OUT, "w", encoding="utf-8").write("\n".join(uniq))
print(len(uniq), uniq[:5])
```

## 2. 决策点（容易做错的地方）

| 决策 | 建议 | 理由 |
|---|---|---|
| 大小写 | **保留原文大小写**，只在去重时 `lower()` 比较 | 判据可能按原文全等；擅自 `lower()` 会挂 |
| 顺序 | 按出现顺序（页序 + 行序） | 判据常按顺序逐行比；排序会挂 |
| 结尾换行 | 不要补多余空行；需要时 `"\n".join(...) + "\n"` 只补一个 | 一个空行就可能整份不等 |
| 每行一个 | 一行一个地址，无序号、无逗号 | 便于逐行 diff |
| 尾部标点 | 邮箱后可能跟 `, . )` | 正则以 `[A-Za-z]{2,}` 结尾基本能截断；再 `rstrip(".,;:")` 兜底 |

## 3. 常见漏抽原因

- **两端对齐**：`zhang.san@ example.com`，原文里有空格 → 第 2 条 `re.sub(r"\s+","")` 能救回。
- **跨行**：`zhang.san@\nexample.com` → 同上。
- **连字符断行**：`zhang.san@exam-\nple.com` → 先 `re.sub(r"-\n", "", t)` 再找。
- **图片里的邮箱**：抽不到就是抽不到，要在结论里说明（`page.images` 非空且 `chars` 少 → 扫描件）。
- **表格**：`extract_text()` 可能把单元格拼成一行，邮箱反而被连在一起 → 用 `page.extract_tables()` 再遍历单元格。

## 4. 自检

```python
lines = open(OUT, encoding="utf-8").read().splitlines()
assert lines, "空文件"
assert all(EMAIL.fullmatch(x) for x in lines), [x for x in lines if not EMAIL.fullmatch(x)][:3]
assert len(lines) == len(set(x.lower() for x in lines)), "有重复"
print(len(lines), "addresses; first:", lines[0])
```

再用一次"漏检反查"：对每页 `flat` 文本数一遍 `@` 出现次数，若明显多于抽到的数量，说明有更多写法没覆盖到，回去补规则。
