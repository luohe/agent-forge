# 构建期 vendored 数据资产

console 镜像构建期要用的语料/BPE 数据,打成 tar.gz 进仓,构建时 COPY 解压,
**免外网下载**(原本 nltk 走 raw.githubusercontent.com、tiktoken 走 Azure blob,
构建机冷拉慢且断流频繁,三重兜底仍然刷屏/卡死)。

| 压缩包 | 内容 | 解压目标 |
|---|---|---|
| `nltk-data.tar.gz` | nltk 语料:`tokenizers/{punkt,punkt_tab}`、`taggers/{averaged_perceptron_tagger,averaged_perceptron_tagger_eng}`、`corpora/stopwords` | `/usr/local/share/nltk_data` |
| `tiktoken-cache.tar.gz` | tiktoken `gpt2`(r50k_base)BPE 2 文件 | `${TIKTOKEN_CACHE_DIR}`=/app/api/.tiktoken_cache |

## 与 Dockerfile 的对应关系

构建日志里不再出现 `nltk download 第N次失败` / `tiktoken 预下载 第N次失败`
这类重试刷屏——下载与重试循环已删除,只剩 COPY + 两行 tar。

## 重新生成(语料版本升级时)

用 api 同级 venv 的**生产同版**库下载,再打包(顶层是 tokenizers/taggers/…,
不带 nltk_data 外衣):

```bash
cd docker/agent-forge
mkdir -p /tmp/nltk_dl /tmp/tt_dl
NLTK_DATA=/tmp/nltk_dl ../../api/.venv/bin/python -c "
import nltk, os
d = os.environ['NLTK_DATA']
for p in ['punkt','punkt_tab','averaged_perceptron_tagger',
          'averaged_perceptron_tagger_eng','stopwords']:
    assert nltk.download(p, download_dir=d, quiet=True)
"
TIKTOKEN_CACHE_DIR=/tmp/tt_dl ../../api/.venv/bin/python \
  -c "import tiktoken; tiktoken.encoding_for_model('gpt2')"
COPYFILE_DISABLE=1 tar -czf vendor/nltk-data.tar.gz      -C /tmp/nltk_dl .
COPYFILE_DISABLE=1 tar -czf vendor/tiktoken-cache.tar.gz -C /tmp/tt_dl .
rm -rf /tmp/nltk_dl /tmp/tt_dl
```

⚠️ nltk>=3.9 要求 `punkt_tab` 和 `averaged_perceptron_tagger_eng`(名称带 _eng),
与旧版 `punkt`/`averaged_perceptron_tagger` 并存——重新生成时必须两者都下,
构建期 Dockerfile 里的旧命令只下旧名,运行时会 LookupError。
