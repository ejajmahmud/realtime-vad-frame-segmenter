"""CLI for Realtime VAD Frame Segmenter."""
import argparse
import json
import math
import struct
from typing import List, Optional
from .core import RealtimeVadSegmenter, VadConfig


def _synth_sine(freq_hz: float, duration_ms: int, amp: int, sample_rate: int = 16000) -> bytes:
    n = (sample_rate * duration_ms) // 1000
    return b"".join(
        struct.pack("<h", int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)))
        for i in range(n)
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Segment PCM16 audio into speech utterances using pure-Python VAD")
    parser.add_argument("--rms-threshold", type=float, default=500.0, help="RMS speech energy threshold")
    parser.add_argument("--hangover", type=int, default=4, help="Hangover frames after speech ends")
    parser.add_argument("--min-speech", type=int, default=3, help="Minimum active speech frames")
    parser.add_argument("--pre-roll", type=int, default=2, help="Pre-roll frames prepended to speech")
    args = parser.parse_args(argv)

    cfg = VadConfig(
        energy_threshold_rms=args.rms_threshold,
        hangover_frames=args.hangover,
        min_speech_frames=args.min_speech,
        pre_roll_frames=args.pre_roll,
    )
    silence = b"\x00" * (cfg.frame_bytes * 6)
    speech = _synth_sine(350.0, 200, 4000, cfg.sample_rate)
    stream = silence + speech + silence

    vad = RealtimeVadSegmenter(cfg)
    segments = vad.segment_stream(stream)
    out = [
        {
            "start_ms": s.start_ms,
            "end_ms": s.end_ms,
            "speech_frame_count": s.speech_frame_count,
            "total_frame_count": s.total_frame_count,
            "peak_rms": s.peak_rms,
            "byte_len": len(s.pcm16_bytes),
        }
        for s in segments
    ]
    print(json.dumps({"segment_count": len(out), "segments": out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
