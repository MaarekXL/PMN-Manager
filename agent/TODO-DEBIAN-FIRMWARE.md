# Follow-up tasks for Debian and firmware

## Debian agent

- [ ] Discover all physical adapters and associate each with a stable PCI identity. Keep assignments when enumeration order changes.
- [ ] Add persistent per-GPU enablement and ID settings to the systemd deployment. Provide configuration validation, a dry run and clear diagnostics for duplicate or exhausted IDs.
- [ ] Migrate the current single-GPU configuration without moving its ID. Validate NVIDIA, AMD, Intel Arc and integrated GPUs on real Debian systems.
- [ ] If the firmware gains reservations, implement its negotiation and renewal while retaining manual IDs for current displays.

## Firmware

- [ ] Specify a machine-readable protocol for listing occupied slots and reserving one of the 16 IDs. Define authentication, stable client identity, reservation lifetime and restart behavior.
- [ ] Make assignment atomic and preserve compatibility with existing UDP v1 agents. Define how unmanaged or late-arriving v1 senders interact with reserved IDs before enabling reassignment.
- [ ] Acknowledge lease or conflict outcomes so agents can distinguish local UDP sends from confirmed display reception.
- [ ] Validate two PCs starting concurrently, a disconnected or rebooted display, expired reservations, an occupied legacy slot and all 16 slots in use.
- [ ] Confirm UI behavior on the Waveshare display with Windows and Debian agents running together.
