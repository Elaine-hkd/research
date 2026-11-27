---
name: scrapy-json-export
description: Build a one-file Scrapy spider and export scraped items to a JSON file with scrapy runspider, including robots/politeness settings, selector verification, pagination, and feed format differences between .json and .jsonl. Covers why an empty or duplicated feed happens. Use when a task asks to crawl a site and save structured records as JSON.
description_zh: "单文件 Scrapy 爬虫 + JSON 导出：robots 设置、选择器验证、翻页、feed 格式与空结果排查"
description_en: "One-file Scrapy spider with JSON feed export and result sanity checks"
agent_created: true
---

# Scrapy：单文件爬虫 → JSON

演示/文档站通常很小，**不需要 `scrapy startproject`**，一个 `runspider` 就够，省掉工程脚手架的时间。

## 0. 探测

```bash
python3 -c "import scrapy; print(scrapy.__version__)"
python3 -c "import requests; print(requests.get('https://example.com', timeout=10).status_code)"  # 确认能出网
```

## 1. 单文件 spider

```python
# spider.py
import scrapy

class ItemSpider(scrapy.Spider):
    name = "items"
    start_urls = ["https://example.com/tag/xxx/"]
    custom_settings = {
        "ROBOTSTXT_OBEY": False,        # 演示站常被 robots 拦住，抓取前确认允许
        "FEED_EXPORT_ENCODING": "utf-8",
        "LOG_LEVEL": "INFO",
        "DOWNLOAD_DELAY": 0.2,
    }

    def parse(self, response):
        # 选择器按目标页面的 DOM 改；先在 scrapy shell 里验证能出数
        for it in response.css("div.item"):
            yield {
                "title": it.css("h2::text").get(),
                "author": it.css(".author::text").get(),
                "tags": it.css("a.tag::text").getall(),
            }
        nxt = response.css("a.next::attr(href)").get()
        if nxt:
            yield response.follow(nxt, self.parse)
```

```bash
scrapy runspider spider.py -O output/xxx/output.json
```

- `-O` = 覆盖写，`-o` = 追加写；**重跑一定用 `-O`**，否则上一轮的记录会残留。
- `.json` 导出的是 JSON 数组；`.jsonl` / `.jl` 是每行一个对象。判据要数组就用 `.json`。

## 2. 先验证选择器，再写爬虫

```bash
scrapy shell "https://example.com/tag/xxx/" -s ROBOTSTXT_OBEY=False
>>> response.css("div.item h2::text").getall()[:2]
```

选择器错是"空结果"的第一原因。shell 里能出 3 条，spider 里就不会是 0。

## 3. 常见坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 0 items | robots 拒绝 / 选择器错 / 起始 URL 重定向 | `-s ROBOTSTXT_OBEY=False`；shell 验证；`-L DEBUG` 看响应码 |
| 字段为 `None` | `::text` 选到了外层节点 | 换成 `.css("h2::text")`；或 `get(default="")` |
| 重复条目 | 翻页回到同一页 / 多个选择器命中 | 见 `scrapy.dupefilters`；或 `yield` 前用 `seen` 集合去重 |
| 只抓到第一页 | `next` 选择器不对 | 打印 `response.css("a.next::attr(href)").get()` 看是否为 `None` |
| JSON 不是数组 | 用了 `.jsonl` | 改扩展名，或读 `json.loads` 时按行处理 |
| 编码乱码 | 站点非 UTF-8 且未声明 | `FEED_EXPORT_ENCODING="utf-8"`；必要时 `response.encoding = "gbk"` |
| 抓太快被封 | 无 delay | `DOWNLOAD_DELAY` + `AUTOTHROTTLE_ENABLED=True` |

## 4. 自检

```python
import json
OUT = "output/items.json"          # ← 换成 spider 用 -O 实际写出的文件
data = json.load(open(OUT, encoding="utf-8"))
assert isinstance(data, list) and data, "空结果或格式不对"
print(len(data), "items")
print({k: type(v).__name__ for k, v in data[0].items()})
assert all(v not in (None, "", []) for v in data[0].values()), data[0]
```

- 条数与页面可见条数对齐（含翻页总数）。
- 抽样 2 条人工读：文本没被截断、标签是列表、作者非空。
- 若判据要求字段名一致，字典的 key 用任务给的字面量，别自作主张改大小写。

## 5. 交付

- JSON 顶层结构按任务要求（数组 / 对象），UTF-8、`ensure_ascii=False` 更可读。
- 输出文件名严格照任务；爬虫脚本可以留在临时目录，不要塞进输出目录。
