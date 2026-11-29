"""Realtime VAD Frame Segmenter: Pure-Python PCM16 RMS+ZCR Voice Activity Detection."""
from .core import (
    FrameFeatures,
    RealtimeVadSegmenter,
    SpeechSegment,
    VadConfig,
    VadError,
    compute_frame_features,
)
__version__ = "0.1.0"
