# AI Agentic SDV changelog

# 0.1.0
- Initial Debian packaging: installs the full stack tree to
  `/opt/intel/agentic-ai-sdv` with `agentic-ai-sdv` and
  `agentic-ai-sdv-benchmark` entry points on `PATH`.
- Host provisioning (`01-host-installer`), local inference via vLLM and OVMS
  (`02-local-inferencing`), Tier 0/1/2 benchmark harness (`03-benchmarking`)
  and the EdgeMart POS sample demo (`06-demo-retailer`).
- Operator configuration (`hermes-pinned.version`, `deploy.conf`,
  `deploy-ovms.conf`, `hw-profiles.conf`) ships to
  `/etc/intel/agentic-ai-sdv` as dpkg conffiles and is symlinked back into
  the tree, so edits survive package upgrades.
- `02-local-inferencing` is group-writable: `check_p2p_support.sh` caches
  `ze_peer` beside itself and `start.sh` can `docker load` an offline image
  tarball from the same directory.
- `nodejs` and `npm` are hard dependencies: `register-mcp-servers.sh` runs
  `npm install` on the host to build the EdgeMart MCP server before
  registering it with the Hermes gateway.
