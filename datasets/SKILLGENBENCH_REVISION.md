# SkillGenBench 本地修订 v1

本版本独立于原始官方结果。原始数据、trial/result.json 和原始 2/15 不修改。修订是看到失败后进行的诊断，不代表无偏的独立测试集成绩，也不能作为官方榜单分数。

## 离线重评

在仓库根目录使用已有虚拟环境：

```bash
.venv/Scripts/python.exe -m datasets.skillgenbench_regrade --output reports/skillgenbench-revision-v1 --ffmpeg /path/to/ffmpeg
```

需要已有 pdfplumber，以及 pypdf、PyPDF2、pypdfium2 中一种用于无栅格化提取 PDF 页面。视频重评需要 numpy 和 ffmpeg；不需要 Docker、LLM 或 API key。可省略 --ffmpeg，但视频结果会成为 unavailable，不能计成模型失败。完成的修订目录拒绝覆盖，后续改变规则必须使用新的目录/版本。

入口保存：report.json、report.md、original-inventory.json，以及 assets/manifest.json 和修订参考件。每个任务记录原始结果路径、审计标签、保留输出哈希、重评证据和后续行动。重评前后对原数据包和两个历史实验目录逐文件比对 SHA256，若有变化则终止。

## 修订规则

- SoundFile_gen03：以本题真实单声道输入作为无损转换参考，比较音频参数与 PCM 数据。
- PyPDF2_gen01：从当前 19 页输入提取第 8–15 页产生八页参考，比较页数、几何、文字。此检查不宣称验证所有 PDF 对象或图像完全相同。
- SoundFile_gen01、Docling_gen01：原输入无法满足任务，标 asset_invalid，不虚构音频、不用联网新页面替代旧页面。需先提供版本化新输入，再执行新实验；本次不付费重跑。
- PDFPlumber_gtb02：只忽略完全空 CSV 行；非空行按每个单元格精确比较。
- Docling_gen03：支持原生 table_cells、跨行跨列与位置来源。已有文件为临时抢救快照，无法证明与最终评分文件完全相同，因此即使结构校验通过也保留 needs_review。
- Remotion_gen01：按 RIFF chunk 长度和 padding 解析 WAV，验证音频与明确 JSON waveform/envelope 数值；不从任意二进制猜测数组。通过仅代表输出结构符合约定，不代表已证明库调用与波形计算全过程正确。
- MoviePy：比较同一时间输入帧与线性两秒 fade 后输出，检查尺寸、帧率、时长；解码音频而非依赖 nb_samples 字段。gen02 比较音频 fade，gen04 比较音轨保持。固定容差为帧 RGB 通道 MAE≤12，音频 RMS 误差≤max(0.003, 期望值×35%)，时长≤0.15秒、帧率≤0.1fps。此为压缩和帧对齐容差，不按本次输出调参；还应使用合成正负样例检验。
- NeuroKit：撤销高宽比即四行布局的推断，保留 needs_review，需视觉/结构进一步核对。
- Trafilatura：正文范围和作者前缀语义仍有争议，保留 content_disputed，不为了使已有输出通过而统一删除内容。
- Crawl4AI_gen02：撤销文件大小即可证明截图完整的推断；历史截图未留存，无法重评，需先验证新截图检查器再重跑。

输出状态区分 passed、failed、original_pass、asset_invalid、needs_review、unavailable。不要把未解决项目剔除后计算一个替代原始 2/15 的总通过率。

此入口只重评已有输出，不更改正式执行适配器的官方 evaluator，也不自动调用模型。未来执行修订资产时必须显式选用修订协议、记录其 manifest/code 哈希，并保留官方原始实验。
