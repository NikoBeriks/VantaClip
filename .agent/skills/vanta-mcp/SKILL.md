---
name: vanta-mcp
description: Architecture specification and readiness plan for the future VANTA Clips 1.2 MCP Server (specification only — NOT implemented in 1.1.1).
---

# VANTA MCP Server — 1.2 Preparation Spec

> **Status**: Planned for **VANTA Clips 1.2**. Do NOT implement MCP server code during 1.1.x.

## Planned Scope for 1.2
Expose VANTA Clips local backend capabilities cleanly to MCP-compatible AI agents over stdio / local HTTP without bypassing Free Only or DPAPI secret boundaries:

### Planned Read Tools
- `vanta_list_projects` — list cached VODs, transcripts, and metadata.
- `vanta_list_moments` — return Moment Intelligence V3 ranked candidates and scores.
- `vanta_studio_catalog` — list 9 layouts, 12 caption styles, curated brand banners, and Motion Studio assets.
- `vanta_visual_qc_inspect` — run Visual QC 2.1 on an exported MP4 and return separated technical + visual scores.

### Planned Write / Action Tools
- `vanta_analyze_framing` — run `analyze_scene_framing` on `[start_sec, end_sec]`.
- `vanta_build_director_plan` — synthesize an AI Director 2.1 `CompositionSpec`.
- `vanta_render_clip` — render an MP4 via NVENC with Visual QC 2.1 verification.

## Security & Constraints for 1.2
- Localhost / stdio only; never expose DPAPI API keys or raw `secrets.json` in tool responses.
- Enforce `free_only=True` by default on all MCP-invoked LLM operations.
