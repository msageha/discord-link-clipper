from pathlib import Path

import av
import mlx_whisper
import numpy as np

# whisper が受け取る音声の形式 (16 kHz・mono・float32)。
_SAMPLE_RATE = 16_000
# 初回の実行で Hugging Face から取得し、~/.cache/huggingface に置く。
_WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def transcribe(media_path: Path) -> str:
    """動画・音声ファイルの音声を文字起こしする。音声トラックが無ければ空文字を返す。

    処理に数十秒以上かかり、その間 thread を占有する。
    """
    with av.open(str(media_path)) as container:
        if not container.streams.audio:
            return ""
        resampler = av.AudioResampler(format="flt", layout="mono", rate=_SAMPLE_RATE)
        chunks = [
            resampled.to_ndarray()
            for frame in container.decode(audio=0)
            for resampled in resampler.resample(frame)
        ]
        chunks.extend(resampled.to_ndarray() for resampled in resampler.resample(None))
    if not chunks:
        return ""
    audio = np.concatenate(chunks, axis=1).flatten()
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=_WHISPER_MODEL)
    return str(result["text"]).strip()
