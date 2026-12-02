# Follow-up tasks for Debian and firmware

## Debian agent

- [x] Discover PCI graphics adapters and keep assignments when enumeration order changes.
- [x] Add persistent GPU mappings, local validation and diagnostics for duplicate or exhausted IDs.
- [x] Preserve the single-GPU configuration and its existing ID.
- [x] Negotiate and renew reservations while retaining manual IDs for current displays.
- [ ] Validate AMD, NVIDIA and Intel Arc sensors on corresponding Debian hardware.

## Firmware

- [x] Specify discovery, authentication, stable client identity, lifetime and restart behavior in [UDP slot reservations](TELEMETRY-LEASES.md).
- [x] Serialize assignment in the receiver task and preserve compatibility with UDP v1 agents.
- [x] Acknowledge signed claims and conflicts so agents can distinguish local sends from confirmed reception.
- [x] Limit automatic assignments to PC1–PC7 and restore slot preferences after a restart.
- [ ] Validate two PCs starting concurrently, a disconnected or rebooted display, expired reservations, an occupied legacy slot and all 16 slots in use.
- [ ] Confirm UI behavior on the Waveshare display with Windows and Debian agents running together.
