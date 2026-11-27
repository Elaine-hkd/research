---
name: stegano-lsb-reveal
description: Recover a hidden message from a PNG with Stegano's reveal API, including a bounded sweep over built-in generators that cannot hang, fallbacks to the red/exifHeader channels, and honest handling of false positives from the length-prefix protocol. Use when a task gives an image that is said to contain a hidden string.
description_zh: "用 Stegano 从图片里取出隐藏消息：默认通道优先 + 有界生成器扫描 + 其它隐藏通道兜底"
description_en: "Recover a Stegano LSB message with a bounded generator sweep"
agent_created: true
---

# Stegano：从图片里取出隐藏消息

**先跑默认通道**。绝大多数图用的是 `identity` 生成器，`lsb.reveal(path)` 一条命令就出结果。
只有在默认通道失败时，才进入生成器扫描——而扫描必须**自己加迭代上限**，否则会挂死（见第 2 节）。

## 1. 默认通道（3 秒）

```python
from stegano import lsb
print(repr(lsb.reveal("input/xxx_input.png")))
```

拿到可读串就结束，**不要为了"再确认一下"去穷举所有生成器**。判据通常只要结果，不接受"我在验证"。

## 2. 有界扫描（默认失败时才用）

库里的 `reveal` 是 `while True`：靠
(a) 下标越界抛 `IndexError`，或 (b) 命中 `"长度:"` 前缀 —— 两者都不发生时**永不返回**。
小周期生成器（例如只有几位状态、只产出 0..3 的 LFSR 类）永远落在图内，就是死循环。

自己写循环，加"像素上限 + 时间预算"：

```python
import time
from stegano import tools
from stegano.lsb import generators as g

def reveal_capped(path, gen, budget=8.0):
    r = tools.Revealer(path, "UTF-8")
    w, h = r.encoded_image.size
    total = w * h
    t0 = time.monotonic()
    for i in range(total):
        n = next(gen)
        if n >= total:                      # 越界就停，别让 PIL 抛异常掩盖原因
            return None
        q, rem = divmod(n, w)               # 用 divmod，别用 int(n/w)（大整数转 float 会溢出）
        if r.decode_pixel((rem, q)):
            return r.secret_message
        if (i & 0xFFFF) == 0 and time.monotonic() - t0 > budget:
            return None                     # 慢生成器也要能被掐掉
    return None
```

候选清单（按"最可能"排序，命中即停）：

```python
SRC = "input/xxx_input.png"        # ← 换成待检的图片

CANDIDATES = [
    ("identity", g.identity),
    ("fibonacci", g.fibonacci),
    ("log_gen", g.log_gen),
    ("triangular_numbers", g.triangular_numbers),
    ("eratosthenes", g.eratosthenes),
    ("composite", g.composite),
    ("mersenne", g.mersenne),
    ("fermat", g.fermat),
] + [(f"ackermann_{m}", lambda m=m: g.ackermann(m)) for m in (1, 2, 3)] \
  + [(f"LFSR_{m}", lambda m=m: g.LFSR(m)) for m in range(2, 12)]

for name, factory in CANDIDATES:
    try:
        out = reveal_capped(SRC, factory())
    except Exception as e:
        out = None
    print(f"{name:20s} -> {out!r}")
    if out:
        break
```

## 3. 三种典型返回，含义不同

| 返回 | 含义 | 下一步 |
|---|---|---|
| 正常字符串 | 命中 | 收工，落盘 |
| `None`（越界/预算耗尽） | 该生成器不匹配 | 换下一个 |
| `IndexError: Impossible to detect message` | 解码流里出现"非数字 + 冒号"，明确不匹配 | 换下一个 |

**注意假阳性**：协议是 `"<长度>:<正文>"`，随机比特流偶尔会凑出"数字+冒号"，于是返回一段长度对得上的乱码。
判定标准：结果可打印、长度与声明一致、内容像人话。三条不满足就当没命中。

## 4. 其它隐藏通道（LSB 全失败时）

```python
from stegano import red, exifHeader
try: print("red:", repr(red.reveal(SRC)))
except Exception as e: print("red fail", e)
try: print("exif:", repr(exifHeader.reveal(SRC)))
except Exception as e: print("exif fail", e)
```

`red.reveal` 走红色通道 LSB，`exifHeader.reveal` 读 EXIF 的 UserComment。两者都失败再考虑"图里其实没水印"。

## 5. 执行环境注意

- **不要用 `timeout 300 python3 - <<'PY'` 这种外层包裹**去对抗工具超时：外层工具超时先到（常见 120 s），
  而且 `timeout` 默认会把子进程放进**独立进程组**，外层杀进程组时杀不干净，可能连带把整次运行搞崩。
  要控时就在 Python 里控（上面的 `budget`）。
- 输出 `print` 加 `flush=True` 或 `python3 -u`，否则超时被杀时前面的结果全丢。
- 一次只跑一个候选并打印一行，别把 20 个候选塞进一个不打印的循环。

## 6. 落盘

```python
OUT = "output/hidden.txt"                       # ← 换成要求的输出路径
open(OUT, "w", encoding="utf-8").write(msg)     # 只写答案本身，不加前缀、不加 JSON
```

写入后 `repr()` 读回来确认没有多余空白；判据通常是 `strip()` 后全等。
