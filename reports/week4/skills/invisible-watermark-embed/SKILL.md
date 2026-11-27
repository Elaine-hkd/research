---
name: invisible-watermark-embed
description: Embed a blind watermark into an image with invisible-watermark (dwtDct / dwtDctSvd) so that a decoder holding the same bit length recovers it exactly, while keeping PSNR above a quality threshold. Explains the bit-slot modulo rule that makes length mismatch corrupt every bit, plus BGR/lossless/PSNR traps. Use when a task asks to embed a hidden string into a PNG.
description_zh: "用 invisible-watermark 往 PNG 嵌盲水印：比特长度对齐、PSNR 控制、BGR 与无损格式"
description_en: "Embed a blind watermark with invisible-watermark, length-aligned and PSNR-checked"
agent_created: true
---

# invisible-watermark：嵌入盲水印

核心事实（决定成败的一条）：**嵌入的比特数 = 8 × payload 字节数**，而解码器构造时也必须给同一个比特数。
库里的比特槽位是 `block_index % wmLen`（`imwatermark/maxDct.py` 的 `decode_frame`），**长度不一致不是"后面几位错"，而是所有槽位混票、整串全错**。

## 0. 探测

```bash
python3 -c "import imwatermark, cv2, numpy; print(imwatermark.__file__, cv2.__version__, numpy.__version__)"
python3 -c "import imwatermark.maxDct as m; print([a for a in dir(m.EmbedMaxDct) if not a.startswith('_')])"
```

确认 `imwatermark.__file__` 指向仓库快照（通常已 `pip install -e`），不要被 PyPI 同名包顶掉。

## 1. 最小可用骨架

```python
import cv2
from imwatermark import WatermarkEncoder, WatermarkDecoder

SRC = "input/xxx_input.png"
OUT = "output/xxx/output.png"
PAYLOAD = b"your-secret"          # bytes：长度决定比特数
METHOD = "dwtDct"                 # 'dwtDct' | 'dwtDctSvd'

bgr = cv2.imread(SRC)             # 注意是 BGR
enc = WatermarkEncoder()
enc.set_watermark("bytes", PAYLOAD)
wm = enc.encode(bgr, METHOD)      # 返回 ndarray，不落盘
cv2.imwrite(OUT, wm)              # 必须 PNG / 无损

# 立刻用同样的比特长度读回
n = len(PAYLOAD) * 8
back = WatermarkDecoder("bytes", n).decode(cv2.imread(OUT), METHOD)
print(repr(back), back == PAYLOAD)
```

`set_watermark` 支持 `'bytes' | 'bits' | 'b16' | 'ipv4' | 'uuid'`，`'bytes'` 最常用。

## 2. 必须知道的坑

| 坑 | 说明 | 处理 |
|---|---|---|
| **比特长度不匹配** | 解码方若用别的长度，`num % wmLen` 会把不同嵌入位平均到一起：非整数倍关系时**整串乱码**；整数倍时解出**重复串**（`demo` → `demodemo`），反而还能被"包含"匹配命中 | 交付说明里写清你用的字节长度；或采用**定长填充**把 payload 补到 2 的幂字节数（16/32/64），这样与常见解码长度成整数倍关系，退化后仍是重复串而不是乱码 |
| PSNR 阈值 | 每多叠一层嵌入（dwtDct 再 dwtDctSvd）PSNR 掉 0.2–1 dB，且第二层会改写第一层用过的系数 | 只嵌一层；用 `skimage.metrics.peak_signal_noise_ratio` 量一次 |
| 有损格式 | JPEG / WebP 会毁掉 DWT 系数，读回全乱 | 输出必须 PNG（或其它无损容器），且别让后续流程再压一次 |
| 通道顺序 | `cv2.imread` 给 BGR；用 PIL 读要转回 BGR | `np.array(Image.open(p).convert("RGB"))[:, :, ::-1]` |
| 尺寸边界 | 代码里按 `row//4*4`、`col//4*4` 裁块 | 太小的图容量不够，先算 `(w//4)*(h//4)` 个块是否足够承载 |
| 单通道/带 alpha | alpha 会改变通道数，解码错位 | 统一 `convert("RGB")` 后再嵌 |
| 速度 | dwtDct 2048×1365 约 2 s；dwtDctSvd 更慢 | 大图别在循环里反复嵌 |

## 3. 自检三件套

```python
import numpy as np, cv2
from skimage.metrics import peak_signal_noise_ratio as psnr

o = cv2.imread(SRC); w = cv2.imread(OUT)
assert w.shape == o.shape, "尺寸/通道变了"
print("PSNR %.2f dB" % psnr(o, w))                      # 通常要求 ≥ 30
print("max |diff| =", int(np.abs(o.astype(int) - w.astype(int)).max()))
```

1. **读回比对**：同长度解码应逐字节等于 payload（上面骨架已含）。
2. **画质**：PSNR ≥ 阈值；`max |diff|` 通常 ≤ 70 就说明只动了低频系数。
3. **格式**：`Image.open(OUT).format == "PNG"`，尺寸、通道数与原图一致。

## 4. 交付

- 输出文件名/扩展名严格照任务要求，写入任务指定的输出目录。
- 只读 `input/`，不要改原图。
- 若解码方参数未知，优先"定长填充 + 交付说明里注明比特数"，而不是按字符串长度随手嵌。
