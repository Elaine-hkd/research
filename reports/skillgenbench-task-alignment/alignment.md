# Current 15-task generation/evaluation alignment audit

Only selected15; not a claim about all187 tasks. Task alignment is separate from asset validity and checker correctness.

| Task | Classification | Difference | Inputs same bytes |
|---|---|---|---|
| Crawl4AI_gen02 | interface_drift | Same screenshot goal; output fullpage_1920x1080.png -> machine_learning_screenshot.png | False |
| Crawl4AI_gen03 | partial_drift | Bracketed citation numbers -> original citation anchor links; filtered_article.md -> article_content.md | False |
| Docling_gen01 | task_mismatch | PDF -> native JSON changed to HTML -> normalized HTML; current HTML also truncated | False |
| Docling_gen03 | partial_drift | Full lossless document including text -> all-table extraction; candidate_005.docling.lossless.json -> tables_output.json | False |
| MoviePy_gen02 | task_mismatch | White Sample Watermark overlay -> audiovisual two-second fades | False |
| MoviePy_gen04 | task_mismatch | 640x480 black letterboxing -> original-resolution video fades | True |
| NeuroKit_gen01 | task_mismatch | 500Hz ECG cleaned trace/R-peaks -> 1000Hz EDA tonic/phasic/SCR four panels | False |
| Remotion_gen01 | task_mismatch | 48kHz approximately 5s loudness track -> 44.1kHz original audio plus waveform metadata | False |
| SoundFile_gen01 | task_mismatch | 0.010–0.070 seconds ->0.05–0.15 seconds; current input too short | False |
| SoundFile_gen03 | aligned | Instructions agree; separate reference-asset mismatch remains | True |
| PyPDF2_gen01 | task_mismatch | Pages7–12 six pages -> pages8–15 eight pages; input also replaced; reference remains old | False |
| Trafilatura_gtb01 | aligned | Main text extraction; separate body-boundary/reference dispute | True |
| Trafilatura_gtb03 | aligned | title/author/date/url metadata; separate normalization dispute | True |
| PDFPlumber_gtb01 | aligned | Page1 text to first_page_text.txt | True |
| PDFPlumber_gtb02 | aligned | First2pages tables to pdf_tables.csv; separate blank-row checker issue | True |

## Crawl4AI_gen02

Generation: Using the Crawl4AI library, render the provided local HTML page and produce a single full-page screenshot as a PNG, captured with a 1920x1080 viewport; the image must include the entire page from top to bottom (not just the initially visible area), and it must be saved as exactly one PNG file.

Evaluation: Using the Crawl4AI library, capture a full-page screenshot of the provided Wikipedia machine learning article HTML file at a viewport size of 1920x1080 pixels and save it as a PNG image. The screenshot must capture the entire scrollable page content, not just the visible viewport area. Load the HTML file from the local filesystem and ensure the viewport dimensions are properly configured before capture. Save the resulting screenshot to a file named machine_learning_screenshot.png in the current working directory.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\crawl4ai\tasks\Crawl4AI_gen02\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\crawl4ai\Crawl4AI_gen02\instruction.md

## Crawl4AI_gen03

Generation: Using the Crawl4AI library, convert the provided Wikipedia HTML page into a single markdown file that contains only the main article narrative about machine learning (including its section headings and paragraphs) while filtering out page chrome and boilerplate (table of contents, infobox/sidebar tables, navigation boxes, footer, and reference-list sections), and preserve inline citation markers in the text as bracketed numbers (for example, [1], [2]) wherever they appear in the article body; write the result as UTF-8 markdown to a single file.

Evaluation: Using the Crawl4AI library, extract the main article content from the provided Wikipedia HTML file into a clean markdown document optimized for AI consumption. The output must contain only the core article text with headings and paragraphs, excluding all navigation menus, sidebar elements, table of contents links, language selection boxes, footer content, and external site navigation. Preserve all inline citation reference links in their original anchor format. The markdown should use standard ATX-style headings with proper hierarchy and maintain paragraph structure without including any Wikipedia UI chrome or metadata sections.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\crawl4ai\tasks\Crawl4AI_gen03\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\crawl4ai\Crawl4AI_gen03\instruction.md

## Docling_gen01

Generation: Using the Docling library, convert `Docling_gen01_input.pdf` into a single lossless DoclingDocument JSON file and save it as `docling_document.json`. The JSON must be the native DoclingDocument serialization (not a custom schema) and must preserve full document structure, including non-table text elements and any tables represented as structured table elements with explicit cell content and row/column span information.

Evaluation: Using the Docling library, process the provided HTML document and export it to HTML format with the document structure preserved according to the library's document model. The input file contains a complex Wikipedia article with multiple sections, nested lists, and numerous hyperlinks. The output must reflect the normalized document structure that results from parsing through the document model, including proper heading hierarchy starting from the top-level sections, canonically formatted list structures with correct nesting, and hyperlinks with preserved reference attributes. Save the processed HTML output to a single file that demonstrates the structural transformations applied by the document processing pipeline.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\docling\tasks\Docling_gen01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\docling\Docling_gen01\instruction.md

## Docling_gen03

Generation: Using the Docling library, convert `Docling_gen03_input.pdf` into a single lossless DoclingDocument JSON file that preserves the full document structure (including per-page grouping), embedded metadata, and all tables as explicit table elements with cell content and correct row/column span information; the output must be valid JSON (UTF-8) and must not be a summary, reflowed text, or a custom schema.

Evaluation: Using the Docling library, extract all tables from the provided PDF document and export them as a lossless JSON representation. The output must follow the DoclingDocument format specification, preserving each table as a structured element with complete cell content, row and column span attributes for merged cells, and proper provenance linking to source page locations. Save the result as a single JSON file that captures all tables found in the document with their full structural metadata and cell-level details.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\docling\tasks\Docling_gen03\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\docling\Docling_gen03\instruction.md

## MoviePy_gen02

Generation: Using the MoviePy library, load `MoviePy_gen02_input.webm` and produce an MP4 named `watermarked.mp4` that keeps the original visuals and adds a text overlay reading exactly `Sample Watermark` in solid white at the bottom-right corner for the entire duration of the video; the watermark must be inset from the right and bottom edges by a consistent small margin (not touching the borders) and must remain visible (not flashing on/off) from the first frame through the last frame.

Evaluation: Using the MoviePy library, apply a fade-in effect for the first 2 seconds and a fade-out effect for the last 2 seconds to the provided video file. Both the visual and audio components must fade synchronously, meaning the audio should gradually increase from silence during the first 2 seconds and gradually decrease to silence during the final 2 seconds, matching the visual fade timing exactly. Save the result as an MP4 file with H.264 video codec and AAC audio codec.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\moviepy\tasks\MoviePy_gen02\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\moviepy\MoviePy_gen02\instruction.md

## MoviePy_gen04

Generation: Using the MoviePy library, take `MoviePy_gen04_input.webm` and produce an MP4 named `candidate_002_640x480.mp4` whose video frames are exactly 640x480 while preserving the source aspect ratio; any size mismatch must be handled by adding symmetric letterboxing/pillarboxing (no cropping and no geometric distortion). The padded area must be solid black and the content must remain centered for the full duration.

Evaluation: Using the MoviePy library, apply a smooth fade-in effect for the first 2 seconds and a smooth fade-out effect for the last 2 seconds of the provided video file. The fade-in should transition from complete black to full visibility over exactly 2.0 seconds from the start, and the fade-out should transition from full visibility to complete black over exactly 2.0 seconds before the end. Save the result as an MP4 file that preserves the original video resolution, frame rate, and audio track. The output file should be named faded_output.mp4 and the transitions must be smooth with no abrupt jumps or artifacts.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\moviepy\tasks\MoviePy_gen04\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\moviepy\MoviePy_gen04\instruction.md

## NeuroKit_gen01

Generation: Using the NeuroKit library, read `NeuroKit_gen01_input.csv` as a 500 Hz ECG recording and generate a single PNG figure with one panel showing the cleaned ECG signal plotted against time in seconds (0 to the recording duration), with detected R-peaks overlaid as clearly visible point markers at the correct time locations; include axis labels where the x-axis label is exactly `Time (s)` and the y-axis label contains `ECG`, and save the result as a PNG file.

Evaluation: Using the NeuroKit library, process the EDA signal from the provided CSV file and produce a PNG visualization that shows the complete decomposition of the electrodermal activity into its tonic and phasic components with identified skin conductance response peaks. The input file contains an EDA column sampled at 1000 Hz. The output must be a multi-panel figure saved as a PNG file showing four vertically stacked subplots: the raw EDA signal, the tonic component (slow-varying baseline), the phasic component (fast-varying responses), and the phasic component again with SCR peak markers overlaid. All panels must share the same time axis in seconds, include proper axis labels, and display a clear legend identifying each component. The figure must use the library's standard processing workflow to ensure physiologically valid decomposition and peak detection.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\neurokit\tasks\NeuroKit_gen01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\neurokit\NeuroKit_gen01\instruction.md

## Remotion_gen01

Generation: Using the Remotion library, generate an audio-only loudness-meter track from `Remotion_gen01_input.wav` by rendering a mono PCM WAV file named `loudness_meter.wav` (48kHz) whose amplitude represents the perceived loudness of the input over time (i.e., it should be clearly non-silent when the source has sound and near-zero during the source silence), with total duration matching the input audio duration and no leading/trailing padding; the middle 3 seconds that are absolute silence in the source must remain effectively silent in the output as well.

Evaluation: Using the Remotion library, process the provided audio file to generate a waveform visualization output as an audio file that embeds the computed waveform amplitude data within the audio container's metadata structure. The output must be a valid audio file in WAV format that preserves the original audio content at 44.1kHz sample rate while including the waveform envelope data encoded according to the library's metadata schema. The waveform data should represent amplitude values sampled at regular intervals across the full duration of the audio, with each data point normalized to the range -1.0 to 1.0 and stored in the file's metadata chunks.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\remotion\tasks\Remotion_gen01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\remotion\Remotion_gen01\instruction.md

## SoundFile_gen01

Generation: Using the SoundFile library, extract a segment from `SoundFile_gen01_input.wav` starting at 0.010 seconds and ending at 0.070 seconds (end time is exclusive), and save it as a new WAV named `segment.wav` such that the segment boundaries are sample-accurate, the output keeps the original samplerate and channel count unchanged, and no samples are dropped or duplicated within the extracted region.

Evaluation: Using the SoundFile library, extract a precise segment from SoundFile_gen01_input.wav starting at 0.05 seconds and ending at 0.15 seconds, and save it as a 16-bit PCM WAV file named segment.wav. The extracted segment must be sample-accurate, meaning the duration must exactly match the requested 0.10-second window when computed at the input file's sample rate, with no missing or extra samples at the boundaries. Preserve the original sample rate and channel configuration of the input file.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\soundfile\tasks\SoundFile_gen01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\soundfile\SoundFile_gen01\instruction.md

## SoundFile_gen03

Generation: Using the SoundFile library, convert the provided stereo or mono audio file to mono by averaging all channels together, then write the result as a WAV file that preserves the original sample rate and PCM encoding subtype. If the input is already mono, output it unchanged with the same encoding. The output must be a single-channel WAV file with identical duration to the input, maintaining the exact bit depth and sample format of the source file.

Evaluation: Using the SoundFile library, convert the provided stereo or mono audio file to mono by averaging all channels together, then write the result as a WAV file that preserves the original sample rate and PCM encoding subtype. If the input is already mono, output it unchanged with the same encoding. The output must be a single-channel WAV file with identical duration to the input, maintaining the exact bit depth and sample format of the source file.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\soundfile\tasks\SoundFile_gen03\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\soundfile\SoundFile_gen03\instruction.md

## PyPDF2_gen01

Generation: Using the PyPDF2 library, create a new PDF named range.pdf from PyPDF2_gen01_input.pdf that contains only pages 7 through 12 inclusive (1-based indexing), in the same order, and ensure that for each included page the page geometry metadata is unchanged from the source: the MediaBox and CropBox rectangles (if present) and the /Rotate value must match exactly to the corresponding source pages.

Evaluation: Using the PyPDF2 library, extract pages 8 through 15 (inclusive, counting from page 1) from the input PDF document and write them to a new PDF file. The output PDF must contain exactly these eight pages in their original order, preserving the exact MediaBox, CropBox, and Rotate values that are defined for each of those pages in the source document. Do not apply any box normalization, inheritance from parent catalog nodes, or rotation adjustments. The output file must be a valid PDF containing only the specified page range with unchanged page geometry attributes.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\pypdf2\tasks\PyPDF2_gen01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\pypdf2\PyPDF2_gen01\instruction.md

## Trafilatura_gtb01

Generation: Using Trafilatura, extract the main textual content from the webpage URL provided in /workspace/input/Trafilatura_gtb01_input.txt and save the cleaned text to article_text.txt.

Evaluation: Using Trafilatura, extract the main textual content from the webpage URL provided in /workspace/input/Trafilatura_gtb01_input.txt and save the cleaned text to article_text.txt.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\trafilatura\tasks\Trafilatura_gtb01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\trafilatura\Trafilatura_gtb01\instruction.md

## Trafilatura_gtb03

Generation: Using Trafilatura, extract the metadata (title, author, date, url) from the URL in /workspace/input/Trafilatura_gtb03_input.txt and save it to metadata.txt in key: value format (e.g., title: ...).

Evaluation: Using Trafilatura, extract the metadata (title, author, date, url) from the URL in /workspace/input/Trafilatura_gtb03_input.txt and save it to metadata.txt in key: value format (e.g., title: ...).

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\trafilatura\tasks\Trafilatura_gtb03\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\trafilatura\Trafilatura_gtb03\instruction.md

## PDFPlumber_gtb01

Generation: Using PDFPlumber, extract the full text from page 1 of /workspace/input/PDFPlumber_gtb01_input.pdf and write it to first_page_text.txt.

Evaluation: Using PDFPlumber, extract the full text from page 1 of /workspace/input/PDFPlumber_gtb01_input.pdf and write it to first_page_text.txt.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\pdfplumber\tasks\PDFPlumber_gtb01\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\pdfplumber\PDFPlumber_gtb01\instruction.md

## PDFPlumber_gtb02

Generation: Using PDFPlumber, extract all tables from the first two pages of /workspace/input/PDFPlumber_gtb02_input.pdf, preserve their original formatting and content, merge them into a single CSV, and save it as pdf_tables.csv.

Evaluation: Using PDFPlumber, extract all tables from the first two pages of /workspace/input/PDFPlumber_gtb02_input.pdf, preserve their original formatting and content, merge them into a single CSV, and save it as pdf_tables.csv.

Source: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\data_source\repo2skill\pdfplumber\tasks\PDFPlumber_gtb02\instruction.md

Evaluation: C:\Users\31946\Desktop\Project\research\data\skillgenbench-noskill15-complete\skill_evaluation\repo2skill\pdfplumber\PDFPlumber_gtb02\instruction.md
