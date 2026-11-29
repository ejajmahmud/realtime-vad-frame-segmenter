import io
import json
import math
import struct
import unittest
from contextlib import redirect_stdout
from realtime_vad_frame_segmenter import (
    RealtimeVadSegmenter,
    VadConfig,
    VadError,
    compute_frame_features,
)
from realtime_vad_frame_segmenter.cli import main as cli_main


def _sine_frame(freq_hz: float, amp: int, sample_rate: int = 16000, frame_ms: int = 20) -> bytes:
    n = (sample_rate * frame_ms) // 1000
    return b"".join(
        struct.pack("<h", int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)))
        for i in range(n)
    )


class TestRealtimeVadFrameSegmenter(unittest.TestCase):
    def test_compute_frame_features_rms_and_zcr(self):
        silence = b"\x00" * 640
        f_sil = compute_frame_features(silence)
        self.assertEqual(f_sil.rms, 0.0)
        self.assertEqual(f_sil.zcr, 0.0)

        tone = _sine_frame(400.0, 4000)
        f_tone = compute_frame_features(tone)
        self.assertGreater(f_tone.rms, 2500.0)
        self.assertGreater(f_tone.zcr, 0.02)

    def test_preroll_and_hangover_segment_extraction(self):
        cfg = VadConfig(hangover_frames=2, min_speech_frames=3, pre_roll_frames=2)
        vad = RealtimeVadSegmenter(cfg)
        sil = b"\x00" * cfg.frame_bytes
        speech = _sine_frame(350.0, 3500)
        # 4 silence + 4 speech + 1 micro-pause + 2 speech + 5 silence
        stream = (sil * 4) + (speech * 4) + sil + (speech * 2) + (sil * 5)
        segs = vad.segment_stream(stream)
        self.assertEqual(len(segs), 1)
        # Pre-roll captures 2 frames before frame 4 -> starts at frame 2 (40 ms)
        self.assertEqual(segs[0].start_ms, 40)
        self.assertEqual(segs[0].speech_frame_count, 6)

    def test_transient_click_rejected_by_min_speech_frames(self):
        cfg = VadConfig(hangover_frames=1, min_speech_frames=4, pre_roll_frames=1)
        vad = RealtimeVadSegmenter(cfg)
        sil = b"\x00" * cfg.frame_bytes
        click = _sine_frame(300.0, 5000)
        segs = vad.segment_stream((sil * 3) + (click * 2) + (sil * 4))
        self.assertEqual(segs, [])

    def test_invalid_pcm_and_config_errors(self):
        with self.assertRaises(VadError):
            compute_frame_features(b"\x00\x01\x02")
        with self.assertRaises(VadError):
            VadConfig(sample_rate=16001, frame_ms=7)
        with self.assertRaises(VadError):
            VadConfig(sample_rate=0, frame_ms=20)
        vad = RealtimeVadSegmenter(VadConfig())
        with self.assertRaises(VadError):
            vad.process_frame(b"\x00" * 100)

    def test_cli_main_segments_demo_audio(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--hangover", "3"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["segment_count"], 1)
        self.assertGreaterEqual(data["segments"][0]["speech_frame_count"], 8)


if __name__ == "__main__":
    unittest.main()
