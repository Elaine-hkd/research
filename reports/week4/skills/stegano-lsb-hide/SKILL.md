---
name: stegano-lsb-hide
description: Embed a text message into a PNG with Stegano's LSB API and save a lossless output that a reveal call recovers byte-for-byte. Covers capacity math, the interactive input() trap on non-RGB images, the length-prefix format, and why JPEG output is fatal. Use when a task asks to hide a string inside an image.
description_zh: "用 Stegano LSB 往 PNG 嵌文本，处理容量、非 RGB 交互陷阱、长度前缀与无损保存"
description_en: "Embed text into a PNG with Stegano LSB and verify round-trip"
agent_created: true
---

# Stegano：LSB 嵌入文本

`lsb.hide()` **只返回 PIL.Image，不写文件**；真正落盘靠你自己 `.save()`，且必须是**无损格式**。

## 0. 探测

```bash
python3 -c "import stegano, stegano.lsb.lsb as L; print(stegano.__file__)"
python3 -c "from PIL import Image; im=Image.open('input/xxx.png'); print(im.mode, im.size)"
```

`stegano.__file__` 要在仓库快照里（通常已 `pip install -e`），别被 PyPI 同名包顶掉。

## 1. 最小骨架

```python
from stegano import lsb
from PIL import Image

SRC = "input/xxx_input.png"
OUT = "output/xxx/output.png"
MSG = "your-secret"

im = Image.open(SRC)
if im.mode not in ("RGB", "RGBA"):
    im = im.convert("RGB")

hidden = lsb.hide(im, MSG, encoding="UTF-8", auto_convert_rgb=True)
hidden.save(OUT)                     # PNG：无损

# 立刻读回
print(repr(lsb.reveal(OUT)))
```

## 2. 源码决定的三条硬约束

读 `stegano/tools.py::Hider` 得到，不是经验之谈：

1. **容量**：每个像素承载 3 bit（R/G/B 各 1 位），总容量 `w*h*3` bit，超出抛
   `Exception: The message you want to hide is too long`。
   实际占用 = `8 × (字符数 + "长度前缀")`，前缀是 `str(len(msg)) + ":"`，**字符数本身也吃容量**。
2. **非 RGB 会走交互**：`image.mode not in ("RGB","RGBA")` 时，若 `auto_convert_rgb=False`，
   代码会执行 `input("Convert the image to RGB ? [Y / n]")` —— **在容器/非交互环境里会 EOFError 或挂死**。
   永远传 `auto_convert_rgb=True`（或自己先 `convert("RGB")`）。
3. **保存必须无损**：JPEG/WebP 有损压缩会改写 LSB，读回直接失败。输出只能是 PNG（或 BMP/TIFF 无压缩）。

## 3. 编码参数

`ENCODINGS = {"UTF-8": 8, "UTF-32LE": 32}`（`tools.py:33`）。

- 纯 ASCII/常见字符用默认 `UTF-8`（每字符 8 bit）。
- 含 `ord(c) > 255` 的字符时，8 位容器装不下，位串会错位 → 用 `UTF-32LE`，或先自行编码成 ASCII 安全串（如 base64）再嵌。
- 读的一方必须用**同一个 encoding**，否则长度前缀解析不出来。

## 4. 自检

```python
import numpy as np
from PIL import Image
from stegano import lsb

assert lsb.reveal(OUT) == MSG, "读回不一致"
a = np.array(Image.open(SRC).convert("RGB"))
b = np.array(Image.open(OUT).convert("RGB"))
assert a.shape == b.shape
d = np.abs(a.astype(int) - b.astype(int))
print("max diff", d.max(), "changed px %.1f%%" % (100 * (d.max(axis=2) > 0).mean()))
```

判读：`max diff` 应为 **1**（只改最低位）；出现 >1 说明中间被重采样或有损处理了。
`changed px` **非常小是对的**：LSB 从左上角第一个像素开始顺序写入，一条 7 字符消息只占 ≈18 个像素（2048×1365 图上是 0.0006%）。
如果变化像素遍地都是，反而说明叠了别的处理。

## 5. 交付

- 文件名/扩展名严格照任务，写到任务指定输出目录；`input/` 只读。
- 不要对已嵌过的图再嵌一次：会变成 `隐藏(隐藏(原文))`，`reveal` 出来是带前缀的旧串。
- 交付前用"新进程"再跑一次 `lsb.reveal(OUT)`，排除内存态假成功。
