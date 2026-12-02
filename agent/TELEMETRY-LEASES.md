# UDP slot reservations

Windows 1.x and unpaired Debian agents send their existing JSON v1 packets to UDP port 42100. A legacy sender is identified by its source IPv4 address. A competing address waits for the slot to expire. A legacy packet cannot refresh an authenticated slot even if it comes from the same IP.

A paired Debian agent uses a stable, opaque ID derived from its machine ID and the GPU's PCI address (or `system`). It can request a fixed ID from 0 to 15 or send ID 255 to request an automatic slot in PC1–PC7. PC0 is the default display selection and is used by the main Debian PC in fixed mode. PC8–PC15 are also fixed-only. Fixed streams may use PC1–PC7 and occupy space there while active.

For an automatic request, the firmware keeps the client's active slot if it is in PC1–PC7. Otherwise it gives the client its last saved slot when free, then tries the lowest free slot without a saved owner, then the lowest remaining free slot. Saved assignments are preferences and other agents can use those slots when their owners are offline. A rejected request leaves the previous reservation intact. The firmware processes claims and telemetry on the same task.

Both kinds of slots expire ten seconds after the last accepted sample. Active reservations are in RAM. The firmware batches changed automatic assignments in flash so the returning client can recover its last saved slot after a reboot. Renewing a reservation generates no flash write. After first assignment, wait for the pending save or restart using the administration portal before testing persistence. If a saved slot is occupied, the client can receive a different PC ID.

The shared key is generated in the authenticated administration portal and stored on the display. All paired agents on that display share the same trust level. The key stays out of the UDP frames. Messages use HMAC-SHA-256 with the 32 ASCII characters of the key and lowercase hexadecimal signatures. Telemetry payloads are readable on the network.

## Frames

ASCII fields are separated by a pipe. Signatures cover the bytes before the final pipe and are 64 hexadecimal characters unless specified below.

```text
Q|nonce|signature
H|nonce|boot|stamp|mask|signature
T|stamp|client|signature|json
A|boot|stamp|client|result|id|mask|signature
```

- `Q` requests discovery and includes a new random 32-character hexadecimal nonce. `H` echoes it, supplies the 32-character boot nonce, and lists occupied IDs as a decimal 16-bit mask.
- `stamp` is the display's monotonic clock in microseconds. A challenge is valid for three seconds. The client can use the same challenge for several distinct GPU identities.
- `T` signs `T|boot|stamp|client|json`. Its final field is the exact JSON v1 sample, below 1024 bytes. The JSON ID 255 is accepted only in this frame. The slot owner must present a newer stamp for each accepted update.
- `A` confirms that firmware received the sample and claimed or renewed its slot. `result` is `ok`, `busy`, `full` or `stale`. `id` is the assigned ID on success and `-1` otherwise. `full` means the automatic pool is occupied, even if a fixed-only ID is free. The mask still reports all 16 IDs. Display selection is managed separately through the **PCs** portal.
