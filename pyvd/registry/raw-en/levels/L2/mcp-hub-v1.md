# CCIL Unified MCP Router (/mcp/v1, /mcp/v2, ...)
- **Gateway Endpoint:** `https://0m.ykno.ir/mcp/v1` (routed internally to `127.0.77.1:7101`)
- **Governance Bottleneck:** Every `tools/call` passes through `UAC Gate` (`127.0.77.1:7010/uac/gate`) for route status, agent permission, and battery quota.
- **Included Backends:** Preserves all 12 core execution tools from `codr0` (`127.0.77.1:7100`) plus native governance tools (`ment_health_report`, `uac_battery_status`, `registry_lookup`).
