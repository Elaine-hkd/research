# GitTaskBench 的共享基础镜像。
#
# 上游没有为每题提供镜像，也没有为每题声明依赖：它在仓库根放了一份全局
# requirements.txt（94 条，逐行钉版本），用一份 conda 环境（python 3.10）跑全部
# 54 道题。这里保持同样的形态——一个镜像、所有任务复用，每个 trial 只起独立容器。
#
# 镜像分两部分：
#   1. 评分依赖（本文件内联，见下）：上游 requirements.txt 里被 test_script.py
#      真正 import 到的那批，版本照抄上游。预装是为了让「评分脚本 import cv2
#      失败」这类问题在构建期暴露，而不是变成一条 reward=0 的假阴性 trial。
#   2. 任务依赖：仍由索引里的 install / python_packages 在 setup 阶段装进容器，
#      镜像不预装任务库，否则任务会退化成「调 PyPI 上的包」而不是「用仓库」。
#
# 上游评测是 CPU、可联网：不装 CUDA，容器默认走 bridge 网络。
FROM python:3.10-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# bash 是工具层的硬依赖；git/build-essential 供 `pip install -e` 与 pesq 编译；
# ripgrep 是 agent 读源码时的常用检索工具，缺了会白跑一次命令（exit 127）。
# libgl1/libglib2.0-0 是 opencv 的运行时依赖，缺了 `import cv2` 直接报 libGL.so.1；
# libsndfile1/ffmpeg 供 soundfile / pydub / librosa 读写音频。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        build-essential \
        ca-certificates \
        curl \
        ffmpeg \
        git \
        libgl1 \
        libglib2.0-0 \
        libsndfile1 \
        ripgrep \
    && rm -rf /var/lib/apt/lists/*

# 仓库多为 setup.py 时代的老布局，保留可用的构建后端。
RUN python -m pip install --no-cache-dir --upgrade \
        "pip<25" \
        "setuptools<76" \
        wheel

# --- 评分依赖（第一层：纯 wheel，无编译风险）---------------------------------
# 版本全部取自上游 requirements.txt。国内源在这里只是加速，版本仍钉死，
# 避免「装到最新版」引起的版本漂移——numpy 2.x 会让 basicsr 与老 skimage 调用崩。
RUN python -m pip install --no-cache-dir \
        "numpy==1.24.4" \
        "pillow==10.4.0" \
        "opencv-python==4.11.0.86" \
        "scikit-image==0.24.0" \
        "scipy==1.13.1" \
        "pandas==2.2.3" \
        "requests==2.32.3" \
        "charset-normalizer==3.4.2" \
        "Levenshtein==0.27.1" \
        "jiwer==3.1.0" \
        "mir_eval==0.8.2" \
        "librosa==0.11.0" \
        "soundfile==0.13.1" \
        "pydub==0.25.1" \
        "stegano==0.11.3" \
        "pypdf==5.5.0" \
        "jieba==0.42.1" \
        "tqdm==4.67.1" \
        "PyWavelets==1.6.0" \
        --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# --- 评分依赖（第二层：torch 系与需要编译的包）--------------------------------
# torch 用 CPU 轮子：上游钉的是 +cu113，容器无 GPU 且该 wheel 只编译到 sm_86，
# 在 Blackwell 上反而跑不了。版本号仍是 1.11.0，只换算力后端。
# 上游 requirements.txt 同时钉了 nvidia-*-cu12，与 cu113 自相矛盾，这里不采用。
RUN python -m pip install --no-cache-dir \
        -f https://mirrors.aliyun.com/pytorch-wheels/cpu/ \
        "torch==1.11.0+cpu" \
        "torchvision==0.12.0+cpu"

# basicsr 依赖 torchvision 0.12 里的 functional_tensor（新版已移除），故必须在
# torch 之后单独装；lpips 同理。clip 上游就是从 GitHub 装的（PyPI 上的同名包
# 是剪贴板工具），保持一致。invisible-watermark 是上游清单漏掉的一项，补在这里。
#
# tb-nightly 是 basicsr 自己写死在 install_requires 里的依赖，换成稳定版
# tensorboard 不能满足；而 nightly 元数据国内源不镜像（实测 TUNA 上该版本
# 不存在）。所以单独一层从官方 PyPI 装，装好后再装 basicsr 就不会再解析它。
RUN python -m pip install --no-cache-dir --timeout 60 --retries 3 \
        --index-url https://pypi.org/simple/ \
        "tb-nightly==2.20.0a20250511"

RUN python -m pip install --no-cache-dir \
        -f https://mirrors.aliyun.com/pytorch-wheels/cpu/ \
        "lpips==0.1.4" \
        "basicsr==1.4.2" \
        "invisible-watermark==0.2.0" \
        "clip @ https://github.com/openai/CLIP/archive/refs/heads/main.zip" \
        --extra-index-url https://pypi.tuna.tsinghua.edu.cn/simple

# pesq 只有 sdist（C 扩展），单独一层便于定位编译失败。
RUN python -m pip install --no-cache-dir "pesq==0.0.4" \
        --extra-index-url https://pypi.tuna.tsinghua.edu.cn/simple

# --- 构建期正向校验 ---------------------------------------------------------
# 逐个 import 而不是只跑一次 `python -c pass`：上游有 4 道题的 import 写在
# try/except 里，缺依赖时不崩、只静默跳过某项检查（AnimeGANv3_01/02 会因此
# 判得更松）。这里要求全部可导入，缺一个就让构建失败，不留给评分阶段。
RUN python -c "\
import numpy, PIL, cv2, skimage, scipy, pandas, requests, charset_normalizer; \
import Levenshtein, jiwer, mir_eval, librosa, soundfile, pydub, stegano; \
import pypdf, jieba, tqdm, pywt, torch, torchvision; \
import lpips, basicsr, imwatermark, pesq, clip; \
print('评分依赖全部可导入：', numpy.__version__, '| torch', torch.__version__)"

WORKDIR /task
