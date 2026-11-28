# OpenComputer-V3

Source preview of Computer Control V3, an AI computer-control system with scoped workspace operations, local authorization, MCP integration and isolated Linux GUI sessions.

**Status:** pre-release source snapshot; not an independently installable release. Only Linux/Xubuntu deployment has been examined. Windows, macOS, Android, universal GUI control, autonomous upgrades and independent installation are future work, not supported claims.

## Architecture
- workspace_files.py: scoped file operations
- authorization.py and authorized_gateway.py: authorization and gateway
- mcp_authorized.py: MCP interface
- isolated_gui*.py and gui_sessions.py: isolated GUI execution
- software_*.py: software tasks and workflows

## Build and security limitations
The isolated display runtime must be rebuilt reproducibly from verified upstream dependencies. This snapshot intentionally omits machine-specific authorization databases, tunnel configuration, pairing information, API keys, screenshots, logs, local software approvals, cached bytecode and bundled display binaries. Do not copy these from a live installation into a public repository. Do not expose the gateway without its intended authorization controls. Python syntax was checked; clean installation, integration tests, dependency license review and a complete security audit remain pending.

## License
Apache-2.0 is the proposed license for original project code, subject to confirmation of ownership and third-party rights before public release.
