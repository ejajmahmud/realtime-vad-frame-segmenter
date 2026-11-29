"""Pure-Python PCM16 RMS energy + zero-crossing-rate VAD segmenter with pre-roll and hangover."""
import math
import struct
from collections import deque
from dataclasses import dataclass
from typing import Deque, List, Optional


class VadError(ValueError):
    """Raised on malformed PCM16 bytes or invalid VAD configuration."""


@dataclass(frozen=True)
class VadConfig:
    """Configuration for PCM16 streaming Voice Activity Detection."""
    sample_rate: int = 16000
    frame_ms: int = 20
    energy_threshold_rms: float = 500.0
    min_zcr: float = 0.005
    max_zcr: float = 0.50
    hangover_frames: int = 5
    min_speech_frames: int = 3
    pre_roll_frames: int = 2

    def __post_init__(self) -> None:
        if self.sample_rate <= 0 or self.frame_ms <= 0:
            raise VadError("sample_rate and frame_ms must be positive")
        if (self.sample_rate * self.frame_ms) % 1000 != 0:
            raise VadError("sample_rate * frame_ms must yield an integer sample count")
        if self.energy_threshold_rms <= 0:
            raise VadError("energy_threshold_rms must be positive")
        if not (0.0 <= self.min_zcr <= self.max_zcr <= 1.0):
            raise VadError("Require 0.0 <= min_zcr <= max_zcr <= 1.0")
        if self.hangover_frames < 0 or self.min_speech_frames < 1 or self.pre_roll_frames < 0:
            raise VadError("Invalid frame count parameters")

    @property
    def frame_samples(self) -> int:
        return (self.sample_rate * self.frame_ms) // 1000

    @property
    def frame_bytes(self) -> int:
        return self.frame_samples * 2


@dataclass(frozen=True)
class FrameFeatures:
    """Acoustic features extracted from a single PCM16 frame."""
    rms: float
    zcr: float
    sample_count: int


@dataclass
class SpeechSegment:
    """Segmented speech utterance including pre-roll and hangover audio."""
    start_ms: int
    end_ms: int
    speech_frame_count: int
    total_frame_count: int
    peak_rms: float
    pcm16_bytes: bytes


def compute_frame_features(pcm16_bytes: bytes) -> FrameFeatures:
    """Compute RMS energy and zero-crossing rate for little-endian signed PCM16 audio."""
    if not pcm16_bytes or len(pcm16_bytes) % 2 != 0:
        raise VadError("pcm16_bytes must be non-empty and have an even byte length")
    sample_count = len(pcm16_bytes) // 2
    samples = struct.unpack(f"<{sample_count}h", pcm16_bytes)

    sum_sq = 0
    crossings = 0
    prev = samples[0]
    sum_sq += prev * prev
    for s in samples[1:]:
        sum_sq += s * s
        if (prev >= 0 > s) or (prev < 0 <= s):
            crossings += 1
        prev = s

    rms = math.sqrt(sum_sq / sample_count)
    zcr = crossings / (sample_count - 1) if sample_count > 1 else 0.0
    return FrameFeatures(rms=round(rms, 4), zcr=round(zcr, 6), sample_count=sample_count)


class RealtimeVadSegmenter:
    """Streaming VAD state machine with pre-roll ring buffer and hangover smoothing."""

    def __init__(self, config: Optional[VadConfig] = None) -> None:
        self.config = config or VadConfig()
        self._pre_roll: Deque[bytes] = deque(maxlen=self.config.pre_roll_frames)
        self._frame_idx = 0
        self._in_speech = False
        self._hangover_left = 0
        self._active_speech_frames = 0
        self._segment_start_frame = 0
        self._segment_frames: List[bytes] = []
        self._peak_rms = 0.0

    def is_speech_frame(self, features: FrameFeatures) -> bool:
        """Classify frame as speech using RMS energy threshold and ZCR voice band."""
        return (
            features.rms >= self.config.energy_threshold_rms
            and self.config.min_zcr <= features.zcr <= self.config.max_zcr
        )

    def process_frame(self, pcm16_bytes: bytes) -> Optional[SpeechSegment]:
        """Process one fixed-size PCM16 frame; returns a SpeechSegment when an utterance ends."""
        if len(pcm16_bytes) != self.config.frame_bytes:
            raise VadError(
                f"Expected {self.config.frame_bytes} bytes per frame, got {len(pcm16_bytes)}"
            )
        feats = compute_frame_features(pcm16_bytes)
        voiced = self.is_speech_frame(feats)
        emitted: Optional[SpeechSegment] = None

        if not self._in_speech:
            if voiced:
                self._in_speech = True
                self._hangover_left = self.config.hangover_frames
                self._active_speech_frames = 1
                self._peak_rms = feats.rms
                pre = list(self._pre_roll)
                self._segment_start_frame = max(0, self._frame_idx - len(pre))
                self._segment_frames = pre + [pcm16_bytes]
                self._pre_roll.clear()
            else:
                self._pre_roll.append(pcm16_bytes)
        else:
            self._segment_frames.append(pcm16_bytes)
            if voiced:
                self._active_speech_frames += 1
                self._hangover_left = self.config.hangover_frames
                self._peak_rms = max(self._peak_rms, feats.rms)
            elif self._hangover_left > 0:
                self._hangover_left -= 1
            else:
                emitted = self._finalize_segment(end_frame=self._frame_idx + 1)

        self._frame_idx += 1
        return emitted

    def flush(self) -> Optional[SpeechSegment]:
        """Flush any active buffered speech segment at end-of-stream."""
        if not self._in_speech:
            return None
        return self._finalize_segment(end_frame=self._frame_idx)

    def _finalize_segment(self, end_frame: int) -> Optional[SpeechSegment]:
        total_frames = len(self._segment_frames)
        speech_frames = self._active_speech_frames
        payload = b"".join(self._segment_frames)
        start_ms = self._segment_start_frame * self.config.frame_ms
        end_ms = end_frame * self.config.frame_ms
        peak = self._peak_rms

        self._in_speech = False
        self._hangover_left = 0
        self._active_speech_frames = 0
        self._segment_frames = []
        self._peak_rms = 0.0

        if speech_frames < self.config.min_speech_frames:
            return None

        return SpeechSegment(
            start_ms=start_ms,
            end_ms=end_ms,
            speech_frame_count=speech_frames,
            total_frame_count=total_frames,
            peak_rms=peak,
            pcm16_bytes=payload,
        )

    def segment_stream(self, pcm_stream: bytes) -> List[SpeechSegment]:
        """Segment a contiguous PCM16 byte stream into speech utterances."""
        fb = self.config.frame_bytes
        if len(pcm_stream) % fb != 0:
            raise VadError(f"Stream length {len(pcm_stream)} is not a multiple of frame_bytes {fb}")
        segments: List[SpeechSegment] = []
        for offset in range(0, len(pcm_stream), fb):
            seg = self.process_frame(pcm_stream[offset : offset + fb])
            if seg is not None:
                segments.append(seg)
        tail = self.flush()
        if tail is not None:
            segments.append(tail)
        return segments
