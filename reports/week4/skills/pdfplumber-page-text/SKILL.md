---
name: pdfplumber-page-text
description: Extract clean text from a specific page (or the whole document) of a PDF with pdfplumber, keeping reading order sane for multi-column and table-heavy layouts. Covers layout mode, tolerance tuning, CJK spacing, hyphenation, and the trailing-newline difference that breaks exact comparisons. Use when a task asks to dump PDF page text into a txt file.
description_zh: "用 pdfplumber 抽取 PDF 指定页/全文文本，处理多栏重排、容差、CJK 空格与结尾换行"
description_en: "Extract PDF page text with pdfplumber, layout-aware"
agent_created: true
---

# pdfplumber：按页抽文本

`page.extract_text()` 默认按字符坐标重排，能应付大多数单栏文档；**多栏、表格、页眉页脚**才会出问题。
先跑默认，再按需升级到 `layout=True`。

## 0. 探测

```bash
python3 -c "import pdfplumber; print(pdfplumber.__version__)"
python3 -c "
import pdfplumber
with pdfplumber.open('input/xxx.pdf') as pdf:
    print('pages', len(pdf.pages), 'size', pdf.pages[0].width, pdf.pages[0].height)
    print('chars', len(pdf.pages[0].chars), 'images', len(pdf.pages[0].images))
"
```

`chars == 0` 说明是扫描件（无文本层），pdfplumber 抽不出字，需要 OCR —— 这属于"本库做不到"，要在结论里讲清楚。

## 1. 抽取骨架

```python
import pdfplumber

SRC = "input/xxx_input.pdf"
OUT = "output/xxx/output.txt"
PAGE = 0            # 0-based；整篇就遍历 pdf.pages

with pdfplumber.open(SRC) as pdf:
    page = pdf.pages[PAGE]

    text = page.extract_text()                       # 默认：
    # text = page.extract_text(layout=True)         # 保版式，多栏/表格时更好
    # text = page.extract_text(x_tolerance=2, y_tolerance=3)   # 字被拆开时调小
    if not text:
        text = page.extract_text(layout=True) or ""

open(OUT, "w", encoding="utf-8").write(text)
```

整篇用：

```python
parts = [(p.extract_text() or "") for p in pdf.pages]
text = "\n".join(parts)
```

## 2. 常见坑

| 坑 | 现象 | 处理 |
|---|---|---|
| 多栏被串行 | 左右栏文字交错成一坨 | `layout=True`；或按 `page.crop((x0, top, x1, bottom))` 分栏抽 |
| 页眉页脚 | 每页顶部多一行日期/页码 | 用 `page.crop` 去掉上下边距：`bbox=(0, 40, width, height-40)` |
| 行内断字 | `inter-\nnational` | `re.sub(r"(\w)-\n(\w)", r"\1\2", text)`（谨慎：会误伤真连字符） |
| CJK 被插空格 | `中 文 字` | `re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)` |
| 表格混入正文 | 数字和标题交错 | 该页先用 `page.extract_tables()` 拿表，再把表格区域 `crop` 掉后抽正文 |
| 结尾换行差异 | 判据全等比较时 `\n` 差一个就挂 | `extract_text()` 一般不带结尾换行；**不要自作主张补**，写完 `repr()` 看一眼首尾 |
| 返回 None | 空格页 / 纯图页 | 用 `or ""` 兜底 |

## 3. 自检

```python
chk = open(OUT, encoding="utf-8").read()
print("chars", len(chk), "lines", chk.count("\n") + 1)
print("head:", repr(chk[:60]))
print("tail:", repr(chk[-60:]))
```

- 字符数与 `len(page.chars)` 应在同一量级；差一个数量级说明只抽到了局部（多栏被裁、或用了 `extract_words` 只取了一列）。
- 抽 3 行人工读一遍：读得通顺、没有交错、没有重复段落。
- 与 `pdftotext`/`pypdf` 的结果对一下字符数量级，异常就换工具。

## 4. 交付

- 文本文件 UTF-8、无 BOM；行分隔用 `\n`。
- 只写任务指定的那个文件名；不要附带日志、不要写 JSON 包装。
- 不改 `input/`。
