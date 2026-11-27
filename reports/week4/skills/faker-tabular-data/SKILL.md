---
name: faker-tabular-data
description: Generate reproducible fake tabular data (companies, people, addresses, phones) with Faker and write it as a CSV that survives a strict row/column comparison. Covers locale choice, seeded reproducibility, embedded newlines in addresses, and CSV dialect traps. Use when a task asks for N rows of synthetic records with a fixed set of column names.
description_zh: "用 Faker 生成可复现的假数据表并落成 CSV，处理 locale、随机种子、地址换行和 CSV 方言"
description_en: "Generate reproducible Faker records and export a robust CSV"
agent_created: true
---

# Faker 表格数据生成 → CSV

目标：把「列名 + 行数」这种需求，变成一份**能被逐行逐列比对**的 CSV，而不是"看起来像"的假数据。

## 0. 先确认用的是仓库里的 Faker

```bash
python3 -c "import faker, sys; print(faker.__file__); print(getattr(faker,'VERSION','?'))"
```

- 路径应指向任务给的仓库快照（常见 `code_base/<repo>`，已 `pip install -e`）。
- 若 import 到了 site-packages 里的同名包，先 `export PYTHONPATH=$PYTHONPATH:<repo>` 再跑。
- 别 `pip install` 同名包覆盖仓库版本。

## 1. 最小可用骨架

```python
import csv
from faker import Faker

ROWS = 10                      # ← 行数换成任务要求
COLUMNS = ["Name", "Address", "Phone"]           # ← 列名逐字照抄任务里的写法（示例值）
OUT = "output/xxx/output.csv"

fake = Faker()                 # 需要中文语境就 Faker("zh_CN")
fake.seed_instance(20240101)   # 固定种子 = 可复现，方便自检

# 列名 → provider 的映射，别在循环里写 if/else
FIELD = {
    "Name": fake.name,          # 公司列就换 fake.company
    "Address": fake.address,
    "Phone": fake.phone_number,
}

rows = []
for _ in range(ROWS):
    rows.append({c: FIELD[c]() for c in COLUMNS})

with open(OUT, "w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
```

要点：
- `newline=""` + `lineterminator="\n"`：避免 Windows 上 `\r\n` 混入，很多判据按行 `strip` 比较但有的不 strip。
- 用 `csv` 模块写，不要手拼字符串：`address()` 里**含换行符**，手拼会把 1 行拆成 3 行，行数直接不对。
- 列名大小写、空格、下划线一律照抄任务文本：`Name` 与 `Name `（尾空格）、`Address` 与 `address` 在判据里是两回事。

## 2. 这个库常见的坑

| 坑 | 表现 | 处理 |
|---|---|---|
| 地址/多行字段 | CSV 解析后行数变多 | 用 `csv` 写；读回时用 `csv.reader` 并按「记录数」计数，不按 `\n` 计数 |
| locale 影响格式 | 电话带国家码/地址是日文 | 判据若只要"非空、像样"，随意；若比对格式，按任务语境固定 locale |
| 名字重复 | 5 行里出现 2 个同名公司 | `fake.unique.company()`，或生成后自己 `assert len(set(...)) == ROWS` |
| 每次跑结果不同 | 重跑对不上 | `seed_instance(N)` 固定；同一种子同版本 Faker 输出稳定 |
| provider 不存在 | `AttributeError: no attribute 'xxx'` | `python3 -c "from faker import Faker; f=Faker(); print([m for m in dir(f) if 'phone' in m])"` |

## 3. 自检（写完必须做，30 秒）

```python
import csv
rows = list(csv.DictReader(open(OUT, encoding="utf-8")))
assert len(rows) == ROWS, f"行数 {len(rows)} != {ROWS}"
assert list(rows[0].keys()) == COLUMNS, rows[0].keys()      # 表头顺序也会被比
assert all(all(v.strip() for v in r.values()) for r in rows) # 无空单元格
assert len({r[COLUMNS[0]] for r in rows}) == ROWS            # 首列唯一
print("OK", len(rows), "rows")
```

再 `head -3` 肉眼看一眼：**表头 + 3 条数据**，不应出现半行、错列、`None`。

## 4. 交付

- 文件名/扩展名严格照任务给的名字，放在任务指定的输出目录；**不要改动 input 目录**。
- 编码 UTF-8、无 BOM。
- 只交付要求的那个文件；临时脚本可以留，但别塞进输出目录。
