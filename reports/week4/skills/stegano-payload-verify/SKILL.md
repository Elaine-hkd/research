---
name: stegano-payload-verify
description: Get Stegano LSB payload edge cases right - encoding choice, capacity limits, length-prefix effects, idempotency, and a bit-level diff that proves only the LSB plane changed. Also covers CLI-vs-API equivalence and provenance checks before delivery. Use when an embed task must survive strict verification or when a previous attempt produced an unrecoverable image.
description_zh: "Stegano 载荷边界与交付前核验：编码/容量/长度前缀、幂等性、位级差分与 CLI 对照"
description_en: "Stegano payload edge cases and pre-delivery bit-level verification"
agent_created: true
---

# Stegano 载荷边界 + 交付前核验

嵌入本身只有一行 API，翻车的都是**边界**：编码选错、容量算错、重复嵌、保存有损、交付的不是你以为的那张图。
本技能是一份"交付前必须过"的清单，配合嵌入技能使用。

## 1. 载荷长度怎么算

`Hider` 实际写入的是 `str(len(msg)) + ":" + msg`（`stegano/tools.py`），然后按 encoding 展开成比特：

- `UTF-8` → 每字符 8 bit；`UTF-32LE` → 每字符 32 bit。
- 需要的像素数 ≈ `ceil(总比特数 / 3)`（每像素 RGB 各 1 bit）。
- 总比特数 > `w*h*3` 直接抛 `too long`。

```python
def need_pixels(msg, encoding="UTF-8", bits_per_char=8):
    chars = len(str(len(msg))) + 1 + len(msg)
    return -(-(chars * bits_per_char) // 3)      # 向上取整

w, h = 2048, 1365
print(need_pixels("demo"), "of", w * h)          # 份额越大越稳，太大就换小图/短文案
```

## 2. 编码：什么时候 UTF-8 不够

`a2bits_list` 用 `bin(ord(c))[2:].rjust(8, "0")`。字符码位 > 255 时位串会超过 8 位，**整个比特流错位**，
读回必然失败或读出乱码。

- 纯 ASCII → `UTF-8` 没问题。
- 含中文/emoji → 用 `UTF-32LE`，或先 `base64` 成 ASCII 再嵌（读的一方要反向解码）。
- **嵌入与读取的 encoding 必须一致**，否则连 `"长度:"` 前缀都解析不出来。

## 3. 幂等性：别嵌两次

对已经嵌过的图再 `hide()`，结果是"隐藏(隐藏(原文))"：读出来会带上旧的长度前缀，甚至读成两层。
若不慎重复，回到**原始 input** 重做，不要在中间产物上叠加。

## 4. 位级差分（最硬的验证）

```python
import numpy as np
from PIL import Image
from stegano import lsb

SRC = "input/xxx_input.png"        # ← 原始图
OUT = "output/xxx_output.png"      # ← 嵌入后的图
a = np.array(Image.open(SRC).convert("RGB"))
b = np.array(Image.open(OUT).convert("RGB"))
d = np.abs(a.astype(int) - b.astype(int))

assert a.shape == b.shape, "尺寸/通道变了"
assert d.max() == 1, f"最大通道差 {d.max()}，说明不是纯 LSB 写入（被重采样/有损压缩过）"
print("changed px: %.1f%%" % (100 * (d.max(axis=2) > 0).mean()))
print("readback:", repr(lsb.reveal(OUT)))
```

- `max diff == 1` 是"只动了最低位"的充分证据；出现 2 以上，基本可断定中间过了 JPEG 或有损缩放。
- `changed px` **极小是正常的**：LSB 顺序写入，改动像素数 ≈ `ceil(总比特数 / 3)`，一条几字符的消息在兆像素图上只有十几个像素。
  反过来，如果变化像素成千上万、且 `max diff > 1`，说明中途过了有损压缩或重采样。
- **读回要在新进程里做**：同进程里图片对象可能还在内存，会给你假成功。

## 5. CLI 与 API 对照

仓库通常带 `bin/` 下的命令行入口，与 Python API 应给出**相同**结果。两边都跑一次，能快速定位"是嵌入错了还是读取错了"：

```bash
python3 bin/lsb.py hide -i input.png -m "demo" -o out_cli.png   # 参数名以仓库 --help 为准
python3 bin/lsb.py reveal -i out_cli.png
```

若 CLI 能读出、API 读不出（或反之），问题在参数（encoding / generator / shift），而不是数据。

## 6. 交付前 5 条

1. 文件是 PNG（或其它无损格式），扩展名与任务要求逐字一致。
2. 尺寸、通道数与原图相同。
3. 新进程 `reveal` 得到的目标串与要求**逐字符**相等（含大小写、空格）。
4. 只改了 `input/` 之外的文件；原图未被覆盖。
5. 交付目录里只有要求的那个文件，没有调试脚本、没有中间图。
