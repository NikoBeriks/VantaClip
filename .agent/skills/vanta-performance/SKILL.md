---
name: vanta-performance
description: Hardware budgeting, NVENC Turing optimization, VRAM/RAM limits, and cache reuse for GTX 1660 SUPER (6 GB VRAM) and 16 GB RAM.
---

# VANTA Performance & Hardware Discipline

## Target Hardware Envelope
- **GPU**: NVIDIA GeForce GTX 1660 SUPER (6 GB VRAM, Turing NVENC H.264).
- **RAM**: 16 GB system memory.
- **OS**: Windows 11 x64.

## Mandatory Performance Rules
- **Always prefer `h264_nvenc`** (`-preset p4 -cq 21 -b:v 8M -maxrate 12M -pix_fmt yuv420p`) with automatic CPU `libx264` fallback.
- **Fast Seeking**: place `-ss` before `-i` during clip trimming for instant seeks on multi-hour VODs.
- **Lightweight CV Analysis**: downscale frames to `320x180` for Adaptive Smart Framing (`framing.py`) and sample `6–14` frames per clip (`< 0.4s` CPU overhead, zero VRAM spike).
- **Model Memory Discipline**: keep YAMNet ONNX (`16 MB`) and MediaPipe BlazeFace (`230 KB`) on CPU `onnxruntime`/`mediapipe` so all 6 GB VRAM remains available for CUDA Faster Whisper and NVENC.
- **Cache Reuse**: never re-download valid VODs or re-transcribe cached `transcript.json` files.
