---
name: invisible-watermark-decode
description: Recover a blind watermark from an image with invisible-watermark by sweeping decode methods and bit lengths, then picking the candidate that decodes to readable text. Covers the modulo bit-slot rule, junk-tail trimming, BGR requirement, and the rivaGan model caveat. Use when a task gives a watermarked image and asks for the hidden string.
description_zh: "用 invisible-watermark 扫描 method × 比特长度解出盲水印，处理乱码尾、通道顺序与 rivaGan 依赖"
description_en: "Recover a blind watermark by sweeping methods and bit lengths"
agent_created: true
---

# invisible-watermark：解出盲水印

关键前提：**解码比特长度必须等于嵌入时的比特长度**。库按 `block_index % wmLen` 投票（`maxDct.py:65`），
长度不对时每个槽都会混进别的嵌入位，结果不是"尾部垃圾"而是**整串乱码**。所以正确做法是**扫描长度**，而不是长读一段再取前几个字符。

## 1. 扫描骨架

```python
import cv2
from imwatermark import WatermarkDecoder

SRC = "input/xxx_input.png"
bgr = cv2.imread(SRC)                       # 必须 BGR

METHODS = ("dwtDct", "dwtDctSvd")
LENGTHS = (32, 40, 48, 56, 64, 72, 80, 96, 128, 256)   # 比特数，按需要扩

def printable(s):
    return s and sum(ch.isprintable() and ch != "\x7f" for ch in s) / len(s) > 0.9

hits = []
for m in METHODS:
    for n in LENGTHS:
        try:
            raw = WatermarkDecoder("bytes", n).decode(bgr, m)
        except Exception as e:
            continue
        txt = raw.decode("utf-8", errors="ignore").strip("\x00")
        if printable(txt):
            hits.append((m, n, txt))
            print(f"{m:9s} {n:3d} -> {txt!r}")
```

判定原则：
- **同一个字符串被两种 method、多个长度同时解出来** → 基本就是真答案。
- 只有一个组合解出、且其余都是 `\x7f\x7f…`/`omcooo` 这类噪声 → 也可信，但要再用下面的"长度对齐"验证一次。
- 完全无命中：先怀疑通道（PIL RGBA）、缩放（图片被 resize 过）、有损重压（JPEG）。

### 长度谐波：为什么会有好几个"像答案"的串

实测一组（嵌 4 字节的串、按比特扫描）结果：

| 解码长度 | 解出 |
|---|---|
| 32 bit（真长度） | `demo` |
| 40 bit | `ooooo` |
| 48 bit | `momomo` |
| 64 bit（2× 真长度） | `demodemo` |

因为槽位是 `num % wmLen`：长度是真值的整数倍时，同一个比特被重复投票 → 解出**重复串**；
长度比真值短时，几个槽被同一个比特灌满 → 解出**单字符重复**。

所以规则是：**取最短的、且能"整除解释"其他命中的那个**（`demodemo` → `demo`，`ooooo`/`momomo` 直接丢弃）。
实现上可以再加一条：若命中形如 `s = p*k`（`p` 重复 k 次），就用 `len(p)*8` 重解一次确认。

## 2. 常见坑

| 坑 | 表现 | 处理 |
|---|---|---|
| 长度不匹配 | `'\x7f\x7f\x7fomcooo…'` 这类半可控乱码 | 扩 `LENGTHS` 扫；常见是 `8×字符数` |
| 尾部垃圾 | 前几个字符对、后面一坨 | 嵌入方写了 padding；取可打印前缀即可，别把整串当真值 |
| 通道顺序 | PIL 读进来是 RGB，直接喂进去全乱 | 转 BGR：`np.array(Image.open(p).convert("RGB"))[:, :, ::-1]` |
| `rivaGan` | `WatermarkDecoder.loadModel()` 要下 onnx，离线环境直接抛错 | try/except 跳过；它只支持 32 bit |
| 尺寸被改过 | 全长度都解不出 | 先 `cv2.resize` 回原尺寸再试；DWT 对尺度敏感 |
| 灰度/alpha | 通道数变了，比特流错位 | `convert("RGB")` 统一 |

## 3. 两类水印要分开想

- **定长字节串**（如 6–16 字节的短串）：直接按 `8×len` 解，命中率最高。
- **定长比特/十六进制**：用 `WatermarkDecoder('bits', n)` 或 `'b16'`，别硬当 bytes 解。

## 4. 落盘自检

```python
ans = hits[0][2]
open(OUT, "w", encoding="utf-8").write(ans)     # 一般不要额外加换行
print(repr(open(OUT, encoding="utf-8").read()))
```

- 只写答案本身：不要写 `"watermark: xxx"`、不要 JSON 包装。
- 大小写、空格保留原样；判据常做 `strip()` 全等比较。
- 从 `input/` 只读不写。
